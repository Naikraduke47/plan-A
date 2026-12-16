from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import patch

import agent_demo as agent
from demo_target import DemoTarget
from receiver import Probe
from signals import Journal, Signal


class AgentOrders(unittest.TestCase):
    def setUp(self):
        state = self.state = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(agent, "STATE", state))
        (state / "mt5-worker.stop").touch()
        self.journal = Journal(state / "alerts.sqlite3")
        self.key = "tv-test-2026-01-01T00:00:00Z"
        self.journal.accept(Probe(self.key, time.time()), "capture")
        self.target = DemoTarget(123, state / "terminal64.exe")
        self.pick = self.enterContext(patch.object(agent,"use_desktop_target",return_value=self.target))
        self.enterContext(patch.dict("os.environ", NONG_ZUUS_MAC="0"))
        self.market = self.enterContext(patch.object(agent, "run_round", return_value=0))
        self.pending = self.enterContext(patch.object(agent, "pending_round"))
        self.broker = self.enterContext(patch.object(agent, "DemoTerminal")).return_value
        self.broker.account.return_value.trade_mode = agent.mt5.ACCOUNT_TRADE_MODE_DEMO
        self.positions = self.enterContext(patch.object(agent.mt5, "positions_get", return_value=()))
        self.enterContext(patch.object(agent.mt5, "orders_get", return_value=()))
        self.enterContext(patch.object(agent.mt5, "shutdown"))
        self.output = self.enterContext(patch("builtins.print"))

    def test_installation_one_market_with_exit_and_no_pending(self):
        agent.run(self.key)
        self.market.assert_called_once()
        args = self.market.call_args.args[0]
        self.assertEqual((args.mode, args.side, str(args.lots)), ("demo", "BUY", "0.01"))
        self.assertIs(self.market.call_args.kwargs["verify_exit"], agent.verify_exit)
        self.pending.assert_not_called()
        self.output.assert_called_with("PASS 1/1: BUY 0.01 closed, positions=0 orders=0", flush=True)

    def test_installation_cannot_reuse_test_even_after_interruption(self):
        self.market.return_value = 2
        with self.assertRaisesRegex(ValueError, "not verified"):
            agent.run(self.key)
        for full in (False, True):
            with self.assertRaisesRegex(ValueError, "already used"):
                agent.run(self.key, full=full)
        self.market.assert_called_once()
        self.pending.assert_not_called()

    def test_no_pass_with_remaining_exposure(self):
        self.positions.return_value = (Obj(),)
        with self.assertRaisesRegex(ValueError, "review demo account"):
            agent.run(self.key)
        self.assertFalse(any("PASS" in c.args[0] for c in self.output.call_args_list))

    def test_all_four_in_order_and_explicit_lots(self):
        agent.run(self.key, full=True)
        self.assertEqual([(call.args[0].side, str(call.args[0].lots)) for call in self.market.call_args_list],
                         [("BUY","0.02"),("SELL","0.01")])
        self.assertTrue(all(call.kwargs["verify_exit"] == agent.verify_exit for call in self.market.call_args_list))
        self.assertEqual([call.args[0] for call in self.pending.call_args_list], ["BUY","SELL"])

    def test_no_market_round_for_live_stale_or_missing_test(self):
        self.pick.return_value = replace(self.target, account_type="real")
        with self.assertRaises(ValueError):
            agent.run(self.key)
        self.pick.return_value = self.target
        with self.assertRaises(ValueError):
            agent.run("missing")
        with closing(self.journal.connect()) as db:
            db.execute("UPDATE signals SET updated=updated-1900")
        with self.assertRaises(ValueError):
            agent.run(self.key)
        self.market.assert_not_called()

    def test_stop_or_unconfirmed_result_prevents_next_test(self):
        self.market.return_value = 1
        with self.assertRaises(ValueError):
            agent.run(self.key, full=True)
        self.market.assert_called_once()
        self.pending.assert_not_called()

    def test_stop_during_round_prevents_next_test(self):
        self.market.side_effect = lambda *a, **kw: (self.state/"mt5-worker.stop").unlink() or 0
        with self.assertRaises(ValueError):
            agent.run(self.key, full=True)
        self.market.assert_called_once()
        self.pending.assert_not_called()

    def test_market_exit_requires_same_deal_tag_and_full_volume(self):
        s = Signal("sample", "GOLD", "BUY", time.time(), "0.02", "2900", "3100", "3000")
        a = Obj(ticket=2, order=1, entry=agent.mt5.DEAL_ENTRY_IN, volume=.02, comment=s.tag)
        b = Obj(ticket=5, entry=agent.mt5.DEAL_ENTRY_OUT, volume=.02, price=3001)
        def check():
            agent.verify_exit(self.broker, s, "order=1 deal=2 position=3 lots=0.02", lambda: False)
        with patch.object(agent.mt5,"history_deals_get",return_value=(a,b)) as query:
            check()
            query.assert_called_once_with(position=3)
            b.volume = .01
            with self.assertRaises(ValueError):
                check()
            b.volume = .02
            a.comment = "unrelated"
            with self.assertRaises(ValueError):
                check()

    def test_previous_stopped_session_can_test_but_active_session_cannot(self):
        key = "a"*32
        (self.state/"desktop-session.txt").write_text(key)
        self.journal.desktop_update(key,time.time(),"running",{},"demo")
        with self.assertRaises(ValueError):
            agent.run(self.key)
        self.market.assert_not_called()
        self.journal.desktop_update(key,time.time(),"stopped",{})
        self.assertTrue(agent.stopped_session(self.state))

    def test_wine_waits_for_close_without_reclicking(self):
        s = Signal("planb@test", "GOLD", "BUY", time.time(), "0.02", "2900", "3100", "3000")
        deal_in = Obj(ticket=2, order=1, entry=agent.mt5.DEAL_ENTRY_IN, volume=.02, comment=s.tag)
        deal_out = Obj(ticket=5, order=4, entry=agent.mt5.DEAL_ENTRY_OUT, volume=.02, price=3001)
        position = Obj(identifier=3, ticket=3, symbol="GOLD", volume=.02, comment=s.tag,
                       type=agent.mt5.POSITION_TYPE_BUY)
        import sys
        from unittest.mock import Mock
        mac = Mock()
        self.positions.side_effect = [(position,), (position,), ()]
        with patch.dict("os.environ", NONG_ZUUS_MAC="1"), patch.dict(sys.modules, demo_trade=mac), \
                patch.object(agent.mt5, "orders_get", side_effect=[(), (Obj(),), ()]), \
                patch.object(agent.mt5, "history_deals_get", return_value=(deal_in, deal_out)), \
                patch.object(agent.time, "sleep"):
            agent.verify_exit(self.broker, s, "order=1 deal=2 position=3 lots=0.02", lambda: False)
        mac.close_demo.assert_called_once()
        mac.dismiss_done.assert_called_once_with(self.broker, 3, 4)

    def test_order_before_close_remains_a_hard_stop(self):
        with patch.object(agent.mt5, "orders_get", return_value=(Obj(),)), self.assertRaisesRegex(ValueError, "Trade tab"):
            agent.verify_exit(self.broker, None, "order=1 deal=2 position=3 lots=0.02", lambda: False)
