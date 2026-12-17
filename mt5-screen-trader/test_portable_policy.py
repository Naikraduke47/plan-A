"""Broker-free tests shared with macOS. No terminal, network or credentials."""
import json
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

import planb
from signals import Journal, Signal
from order_management import DesktopBook, pending_review
from trade_policy import bindings

BASE = 1800000000
CANCEL = "CANCEL Buy Stop: XAUUSD ราคา 3000 ไม่ถูกเบรก → ยกเลิกออเดอร์"
MOVE = "BREAKEVEN: XAUUSD Reached 1R Move SL to Entry: 3000"
META = "\nRef-ID: s-1\nSent-At: 2027-01-15T08:00:10Z"


class BookTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("time.time", return_value=BASE+10))
        self.j = Journal(Path(self.enterContext(tempfile.TemporaryDirectory())) / "db")
        planb.initialize(self.j)
        self.db = self.j.connect()
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE desktop_pending(tag,account_key,receipt,status,request,note)")
        self.target = Row(identity="demo1")
        self.api = a = Mock()
        for i, key in enumerate(("ORDER_REASON_CLIENT ORDER_REASON_MOBILE ORDER_REASON_WEB "
                "POSITION_REASON_CLIENT POSITION_REASON_MOBILE POSITION_REASON_WEB ORDER_TYPE_BUY_STOP "
                "ORDER_TYPE_SELL_STOP POSITION_TYPE_BUY POSITION_TYPE_SELL ORDER_STATE_PLACED "
                "ORDER_STATE_CANCELED TRADE_ACTION_REMOVE TRADE_ACTION_SLTP DEAL_ENTRY_IN "
                "TRADE_RETCODE_DONE").split()):
            setattr(a, key, i)
        a.orders_get.return_value = a.positions_get.return_value = ()
        a.terminal_info.return_value = Row(trade_allowed=True, tradeapi_disabled=False)
        a.order_check.return_value = Row(retcode=0)
        broker = Mock(symbol="GOLD")
        broker.account.return_value = Row(trade_expert=True)
        self.book = DesktopBook(a, self.j, broker, self.target, True)
        self.signal = Signal("market@s-1","GOLD","BUY",BASE,"0.3","2995","3005","3000")
        self.item = Row(symbol="GOLD", ticket=10, identifier=10, comment=self.signal.tag,
                        reason=a.POSITION_REASON_CLIENT, volume=.3, magic=0, type=a.POSITION_TYPE_BUY,
                        price_open=3000, sl=2995, tp=3005)
        self.manual = Row(**{**vars(self.item), "ticket": 99, "identifier": 99, "comment": ""})
        self.row = {"id":3, "received_utc":BASE+10}

    def market(self):
        s = self.signal
        self.db.execute("INSERT INTO signals VALUES(?,?,'demo','filled',?,?)",
                        (s.signal_id,json.dumps(asdict(s)),"order=10 deal=11 position=10",BASE+1))
        self.db.execute("INSERT INTO desktop_submissions VALUES(?,'demo1','0.3')",(s.signal_id,))
        self.api.positions_get.side_effect = lambda **k: (self.item,) if "ticket" in k else (self.manual,self.item)
        self.api.history_deals_get.return_value = (Row(order=10, comment=s.tag, symbol="GOLD",
            position_id=10, volume=.3, entry=self.api.DEAL_ENTRY_IN),)

    def pending(self):
        a, p = self.api, self.item
        p.volume_current = p.volume_initial = .3
        p.state, p.type, p.reason = a.ORDER_STATE_PLACED, a.ORDER_TYPE_BUY_STOP, a.ORDER_REASON_CLIENT
        a.orders_get.return_value = (p,)
        a.positions_get.return_value = (self.manual,)
        event = dict(ref="s-1",side="BUY",lots="0.3",entry="3000",sl="2995",tp="3005")
        self.db.execute("INSERT INTO planb_receipts VALUES(1,?,?)",(BASE+1,json.dumps(event)))
        self.db.execute("INSERT INTO desktop_pending VALUES(?,'demo1',1,'placed','{}','10')",(p.comment,))

    def handle(self, msg, stop=False):
        self.book.handle(self.db,self.row,planb.parse_message(msg),BASE,lambda: stop)

    def test_manual_does_not_block_entry_or_receive_management(self):
        self.api.positions_get.return_value = (self.manual,)
        self.book.check_entry()
        self.handle(MOVE+META)
        self.api.order_send.assert_not_called()

    def test_unknown_is_not_manual(self):
        for comment, magic in [("tv-other",0), ("",7)]:
            self.manual.comment, self.manual.magic = comment, magic
            self.api.positions_get.return_value = (self.manual,)
            self.book.check_entry()
            with self.assertRaises(ValueError):
                self.book.counts((), (self.manual,))
            self.handle(MOVE+META)
            self.api.order_send.assert_not_called()

    def test_entry_with_open_bot_and_manual_position(self):
        self.market()
        self.assertEqual(self.book.counts((),(self.item,self.manual)),(1,1))
        self.book.check_entry()
        self.assertFalse(bindings(self.db,"demo2"))
        self.item.comment = ""
        self.book.check_entry()
        self.handle(MOVE+META)
        self.api.order_send.assert_not_called()

    def test_failed_query_still_blocks_entry(self):
        self.api.orders_get.return_value = None
        with self.assertRaisesRegex(ValueError,"query failed"):
            self.book.check_entry()

    def test_display_cache_tracks_new_tickets_and_does_not_authorize_management(self):
        self.market()
        with patch("order_management.bindings", wraps=bindings) as read:
            for _ in range(3):
                self.assertEqual(self.book.counts((),(self.item,)), (1,0))
            self.assertEqual(read.call_count,1)
            pending = self.second_pending()
            self.assertEqual(self.book.counts((pending,),(self.item,)), (2,0))
            self.assertEqual(read.call_count,2)
            self.db.execute("DELETE FROM desktop_submissions")
            self.handle(MOVE+META)
            self.api.order_send.assert_not_called()

    def second_pending(self, ref="s-2"):
        event = dict(ref=ref,side="BUY",lots="0.3",entry="3000",sl="2995",tp="3005")
        self.db.execute("INSERT INTO planb_receipts VALUES(2,?,?)",(BASE+1,json.dumps(event)))
        self.db.execute("INSERT INTO desktop_pending VALUES('tv-second','demo1',2,'placed','{}','22')")
        return Row(symbol="GOLD",ticket=22,comment="tv-second",volume_current=.3,volume_initial=.3,
                   reason=self.api.ORDER_REASON_CLIENT,magic=0,type=self.api.ORDER_TYPE_BUY_STOP,
                   state=self.api.ORDER_STATE_PLACED,price_open=3000,sl=2995,tp=3005)

    def test_ambiguous_reference_cannot_manage_any_trade(self):
        self.market()
        self.api.orders_get.return_value = (self.second_pending("s-1"),)
        self.handle(MOVE+META)
        self.api.order_check.assert_not_called()
        self.api.order_send.assert_not_called()

    def test_pending_allows_entry_and_cancels_only_referenced_order_once(self):
        self.pending()
        other = self.second_pending()
        def orders(**kw):
            active = (other,self.item) if self.item.state == self.api.ORDER_STATE_PLACED else (other,)
            return tuple(p for p in active if "ticket" not in kw or p.ticket == kw["ticket"])
        self.api.orders_get.side_effect = orders
        self.book.check_entry()
        def send(req):
            self.item.state = self.api.ORDER_STATE_CANCELED
            self.api.history_orders_get.return_value = (self.item,)
            return Row(retcode=self.api.TRADE_RETCODE_DONE)
        self.api.order_send.side_effect = send
        self.handle(CANCEL+META)
        self.assertEqual(self.db.execute("SELECT status FROM management").fetchone()[0],"canceled")
        self.handle(CANCEL+META)
        self.api.order_send.assert_called_once_with(dict(action=self.api.TRADE_ACTION_REMOVE,order=10,symbol="GOLD"))
        self.assertEqual(orders(), (other,))

    def test_be_preserves_tp(self):
        self.market()
        self.api.orders_get.return_value = (self.second_pending(),)
        self.manual.magic = 77  # A separate EA must not receive the SL change or block it.
        def send(req):
            self.item.sl = req["sl"]
            return Row(retcode=self.api.TRADE_RETCODE_DONE)
        self.api.order_send.side_effect = send
        self.handle(MOVE+META)
        self.api.order_send.assert_called_once_with(dict(action=self.api.TRADE_ACTION_SLTP,
            position=10,symbol="GOLD",sl=3000,tp=3005))
        self.assertEqual(self.db.execute("SELECT status FROM management").fetchone()[0],"protected")

    def test_invalid_or_disabled(self):
        self.market()
        for msg in [MOVE, MOVE+META.replace("s-1","other"),MOVE.replace("3000","3001")+META]:
            self.handle(msg)
        self.handle(MOVE+META, True)
        self.book.enabled = False
        self.handle(MOVE+META)
        self.book.enabled = True
        self.api.terminal_info.return_value.tradeapi_disabled = True
        self.handle(MOVE+META)
        self.api.order_send.assert_not_called()

    def test_change_during_preflight(self):
        self.market()
        def change(req):
            self.item.tp = 3009
            return Row(retcode=0)
        self.api.order_check.side_effect = change
        self.handle(MOVE+META)
        self.api.order_send.assert_not_called()

    def test_timeout_never_replays(self):
        self.pending()
        self.api.order_send.side_effect = TimeoutError
        with self.assertRaises(RuntimeError):
            self.handle(CANCEL+META)
        self.row["id"] += 1
        self.handle(CANCEL+META)
        self.api.order_send.assert_called_once()
        self.assertIsNone(pending_review(self.j.path, "demo2"))
        self.assertIn("CANCEL",pending_review(self.j.path, "demo1")["label"])
        with self.assertRaisesRegex(RuntimeError,"unconfirmed"):
            DesktopBook(self.api,self.j,self.book.broker,self.target,False)
        self.item.state = self.api.ORDER_STATE_CANCELED
        self.api.orders_get.return_value = ()
        self.api.history_orders_get.return_value = (self.item,)
        DesktopBook(self.api,self.j,self.book.broker,self.target,False)
        self.assertIsNone(pending_review(self.j.path, "demo1"))
        self.assertEqual(self.db.execute("SELECT status FROM management").fetchone()[0],"canceled")
        self.api.order_send.assert_called_once()

    def test_restart_reconciles_protection_only_with_exact_ticket_levels(self):
        self.market()
        self.api.order_send.return_value = None
        with self.assertRaises(RuntimeError):
            self.handle(MOVE+META)
        self.db.execute("UPDATE management SET status='submitting'")
        self.item.sl, self.item.tp = 3000, 3008
        with self.assertRaisesRegex(RuntimeError,"unconfirmed"):
            DesktopBook(self.api,self.j,self.book.broker,self.target,True)
        self.assertIn("BREAKEVEN",pending_review(self.j.path,"demo1")["label"])
        self.item.tp = 3005
        DesktopBook(self.api,self.j,self.book.broker,self.target,True)
        self.assertEqual(self.db.execute("SELECT status FROM management").fetchone()[0],"protected")
        self.api.order_send.assert_called_once()

    def test_expired_and_missing_stamp(self):
        for msg in (MOVE+META.replace("08:00","07:57"), CANCEL+"\nRef-ID: s-1"):
            with self.assertRaises(ValueError):
                planb.parse_message(msg)

    def test_other_account_and_old_session_cannot_manage(self):
        self.pending()
        self.book.account = "demo2"
        self.handle(CANCEL+META)
        self.book.account = self.target.identity
        self.book.handle(self.db,self.row,planb.parse_message(CANCEL+META),BASE+2,lambda: False)
        self.api.order_send.assert_not_called()

    def test_manual_pending_and_partial_volume(self):
        self.pending()
        self.item.volume_current = .1
        self.handle(CANCEL+META)
        self.api.order_send.assert_not_called()
        self.item.ticket, self.item.comment = 101, "manual"
        self.book.check_entry()

    def test_filled_pending_allows_new_entry_and_cannot_be_canceled(self):
        self.pending()
        self.api.orders_get.return_value = ()
        self.item.type = self.api.POSITION_TYPE_BUY
        self.api.positions_get.return_value = (self.item,)
        self.book.check_entry()
        self.handle(CANCEL+META)
        self.api.order_send.assert_not_called()
