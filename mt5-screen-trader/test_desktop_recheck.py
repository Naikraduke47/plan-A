"""Additional desktop regression checks. Only temporary state, mocks and an in-memory WSGI client."""
import sys, unittest, time, json
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
from unittest.mock import Mock, patch
from datetime import datetime,timezone
from threading import Barrier

import mt5_screen,mt5_worker,planb,order_management,signals
import test_desktop_worker as market
import test_desktop_pending as pending
import test_portable_policy as policy

class Audit(unittest.TestCase):
    def fixture(self,cls):
        t=cls()
        self.addCleanup(t.doCleanups)
        t.setUp()
        return t

    def market_run(self,stop_at):
        t=self.fixture(market.DesktopTests)
        t.now=int(t.now)
        stop=t.state/'mt5-worker.stop'
        broker=Mock(symbol='GOLD')
        broker.validate.return_value=(Mock(ask=3000.01,bid=3000),.01)
        broker.confirm.return_value='order=20 deal=21 position=22'
        form=Mock()
        form.verify.return_value=111
        click=mt5_screen.OrderForm.click
        form.click.side_effect=lambda s,before_dispatch:click(form,s,before_dispatch)
        dispatched=[]
        def after_commit():
            rows=t.journal.recent()
            return bool(rows and rows[0]['status']=='submitting')
        def account():
            if stop_at=='final_account' and after_commit():
                stop.touch()
            if stop_at=='age_during_account' and after_commit():
                now.return_value=t.now+61
            return Mock()
        broker.account.side_effect=account
        def verify(s):
            if stop_at=='post_commit_verify' and after_commit():
                stop.touch()
            if stop_at=='quote_change' and after_commit():
                broker.validate.return_value=(Mock(ask=3004,bid=3003.99),.01)
            return 111
        form.verify.side_effect=verify
        def send(*args):
            dispatched.append(stop.exists())
        def poll(stopped):
            if not t.journal.recent():
                self.assertEqual(t.post(t.text('audit',time.time())), 'queued')
            else:
                stop.touch()
        feed=Mock()
        feed.PendingFeed.return_value.poll.side_effect=poll
        with (patch.dict(sys.modules,planb_pending=feed),
              patch('time.time',return_value=t.now) as now,
              patch('demo_target.use_desktop_target',return_value=t.target),
              patch('mt5_worker.prevent_idle_sleep'),
              patch('mt5_worker.TradingClock',return_value=Mock(reason='',offset=0.0)),
              patch.object(mt5_screen,'DemoTerminal',return_value=broker),
              patch.object(mt5_screen,'OrderForm',return_value=form),
              patch.object(mt5_screen.win32gui,'SendMessageTimeout',side_effect=send),
              patch.object(mt5_screen,'mt5') as api):
            api.positions_get.return_value=api.orders_get.return_value=()
            mt5_worker.run_desktop(t.state,t.session)
        return dispatched
    def test_harness_can_dispatch_in_absence_of_stop(self):
        self.assertEqual(self.market_run('none'), [False])
    def test_stop_before_post_commit_verify_returns(self):
        self.assertEqual(self.market_run('post_commit_verify'),[])
    def test_stop_during_last_account_read(self):
        self.assertEqual(self.market_run('final_account'),[], 'simulated native click while stop marker already present')
    def test_market_expiration_during_last_account_read(self):
        self.assertEqual(self.market_run('age_during_account'),[])
    def test_market_quote_changed_during_commit(self):
        self.assertEqual(self.market_run('quote_change'),[])
    def test_parallel_duplicate_deliveries(self):
        t=self.fixture(market.DesktopTests)
        t.journal.desktop_update(t.session,t.now-2,'running',{},'demo')
        text=t.text('race',t.now)
        data=dict(signal_id='race',sent_at=datetime.fromtimestamp(t.now,timezone.utc).isoformat(),symbol='GOLD',
                  side='BUY',lots='0.28',entry=3000,sl=2990,tp=3010)
        gate=Barrier(12)
        def deliver(n):
            gate.wait()
            return t.post(text) if n%2 else t.post(json.dumps(data),'application/json')
        with ThreadPoolExecutor(max_workers=12) as pool:
            self.assertEqual(Counter(pool.map(deliver,range(12))),{'queued':1,'duplicate':11})
        self.assertEqual(len(t.journal.recent()),1)
        t.journal.restart()
        self.assertEqual(t.post(text),'duplicate')
        self.assertEqual(t.post(json.dumps(data),'application/json'),'duplicate')
    def test_pending_expired_by_sent_at_before_click(self):
        t=self.fixture(pending.PendingSessionTests)
        start=t.bar+1
        sent=datetime.fromtimestamp(start,timezone.utc).isoformat()
        text=('PREP (SHORT): XAUUSD ตั้ง Sell Stop (ราคา Bid): 3000 SL: 3010 TP: 2990 Lot Size: 0.28 '
              'หมดอายุ: '+t.event['expires_thai']+' (เวลาไทย) — ไม่เบรกให้ยกเลิก\nRef-ID: age\nSent-At: '+sent)
        with patch('time.time',return_value=start+58):
            planb.record(t.journal,planb.parse_message(text))
        with patch('time.time',return_value=start+63):
            t.feed.poll(lambda:False)
        self.assertEqual(t.click.call_count,0,'PREP was 63s old at dispatch')
    def test_same_ref_market_after_pending(self):
        t=self.fixture(pending.PendingSessionTests)
        planb.record(t.journal,dict(t.event,ref='a',sent=t.bar+2))
        t.feed.poll(lambda:False)
        self.assertEqual(t.click.call_count,1)
        s=signals.Signal('market@a','GOLD','BUY',t.bar+2,'0.01','2990','3010','3000')
        t.journal.announce('demo')
        t.journal.accept(s,'worker')
        self.assertEqual(t.journal.next('demo'),s)
        with self.assertRaisesRegex(ValueError,'duplicate management'):
            t.journal.submit_desktop(s,t.target,'test')
    def test_pending_ref_missing_on_redelivery(self):
        t=self.fixture(pending.PendingSessionTests)
        planb.record(t.journal,dict(t.event,ref='a',sent=t.bar+2))
        planb.record(t.journal,t.event)
        t.feed.poll(lambda:False)
        self.assertEqual(t.click.call_count,1,'identical untagged PREP alongside referenced PREP')
    def test_pending_ref_added_on_redelivery(self):
        t=self.fixture(pending.PendingSessionTests)
        planb.record(t.journal,t.event)
        planb.record(t.journal,dict(t.event,ref='a',sent=t.bar+2,entry='3000.00'))
        t.feed.poll(lambda:False)
        self.assertEqual(t.click.call_count,1)
    def test_distinct_pending_refs_same_levels(self):
        t=self.fixture(pending.PendingSessionTests)
        t.match.side_effect=[111,222]
        for ref in ('a','b','a','b'):
            planb.record(t.journal,dict(t.event,ref=ref,sent=t.bar+2))
        t.feed.poll(lambda:False)
        self.assertEqual(t.click.call_count,2)
    def test_pending_gets_old_while_form_is_open(self):
        t=self.fixture(pending.PendingSessionTests)
        now=t.bar+58
        with patch('time.time',return_value=now) as clock:
            planb.record(t.journal,dict(t.event,ref='a',sent=t.bar+1))
            def lag(*_):
                if t.form.verify_stop.call_count==2:
                    clock.return_value=t.bar+62
            t.form.verify_stop.side_effect=lag
            t.feed.poll(lambda:False)
        self.assertEqual(t.click.call_count,0)
        t.form.cancel.assert_called_once()
    def test_position_changed_before_management(self):
        t=self.fixture(policy.BookTests)
        t.market()
        def change(req):
            t.item.identifier+=1
            return Mock(retcode=0)
        t.api.order_check.side_effect=change
        t.handle(policy.MOVE+policy.META)
        t.api.order_send.assert_not_called()
    def test_management_timeout_restart_off_then_on(self):
        t=self.fixture(policy.BookTests)
        t.market()
        t.api.order_send.side_effect=TimeoutError()
        with self.assertRaises(RuntimeError):
            t.handle(policy.MOVE+policy.META)
        for enabled in (False,True):
            with self.assertRaisesRegex(RuntimeError,'unconfirmed'):
                order_management.DesktopBook(t.api,t.j,t.book.broker,t.target,enabled)
        t.item.sl=3000
        order_management.DesktopBook(t.api,t.j,t.book.broker,t.target,False)
        self.assertIsNone(order_management.pending_review(t.j.path,'demo1'))
        t.api.order_send.assert_called_once()
    def test_prior_session_manual_trade_never_managed(self):
        t=self.fixture(policy.BookTests)
        t.market()
        t.api.positions_get.side_effect=None
        t.api.positions_get.return_value=(t.manual,)
        t.handle(policy.MOVE+policy.META)
        t.api.order_send.assert_not_called()
    def gap(self,fill):
        t=self.fixture(policy.BookTests)
        t.market()
        t.db.execute('UPDATE signals SET updated=?',(policy.BASE+11,))
        if fill is not None:
            t.api.history_deals_get.return_value[0].time_msc=int((policy.BASE+fill)*1000)
        t.api.order_send.return_value=Mock(retcode=t.api.TRADE_RETCODE_DONE)
        def protect(req):
            t.item.sl=req['sl']
            return Mock(retcode=t.api.TRADE_RETCODE_DONE)
        t.api.order_send.side_effect=protect
        with patch('time.time',return_value=policy.BASE+12):
            t.handle(policy.MOVE+policy.META)
        return t.api.order_send.call_count,t.db.execute('SELECT note FROM management').fetchone()[0]
    def test_management_after_fill_before_local_confirmation(self):
        count,note=self.gap(9.5)
        self.assertEqual(count,1,note)
    def test_gap_missing_fill_time_blocks(self):
        self.assertEqual(self.gap(None)[0],0)
    def test_gap_command_before_fill_blocks(self):
        self.assertEqual(self.gap(10.5)[0],0)
    def test_gap_different_clock_blocks(self):
        self.assertEqual(self.gap(7209.5)[0],0)
if __name__=='__main__':
    unittest.main(verbosity=2)
