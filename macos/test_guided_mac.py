"""Offline acceptance of the Mac wizard with a simulated terminal and clock."""
import contextlib
from decimal import Decimal
import io
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
import unittest
from unittest.mock import Mock, patch

import agent_demo
import bridge
import mac_service as service
import timed_demo as td
from planb_order_once import alert_text
from entry_price import EntryPrice, DEFAULT_MAX_ADVERSE_POINTS

ID = "a"*64
KEY = "b"*32
MSG = alert_text(KEY,"BUY",Decimal("3100"),Decimal("3112"),Decimal("0.01"),entry=Decimal("3106"))


class Guided(unittest.TestCase):
    def setUp(self):
        self.state = Path(self.enterContext(TemporaryDirectory())) / "receiver"
        self.d = td.TimedDemo(self.state, ID, "test")
        self.d.publish(MSG)
        self.s = Obj(side="BUY", symbol="GOLD", lots="0.01", signal_id="planb@"+KEY, tag="tag")
        self.p = Obj(ticket=9, identifier=3, volume=.01, type=td.mt5.POSITION_TYPE_BUY, symbol="GOLD", comment="tag")
        self.enterContext(patch("timed_demo.local_target", return_value=Obj(identity=ID)))
        self.enterContext(patch("demo_trade.demo_only"))
        self.close = self.enterContext(patch("demo_trade.close_demo"))
        self.broker = Mock()
        self.broker.account.return_value.trade_mode = td.mt5.ACCOUNT_TRADE_MODE_DEMO
        self.enterContext(patch("demo_trade.dismiss_done"))
        self.enterContext(patch.dict("os.environ", NONG_ZUUS_MAC="1"))

    def tick(self):
        return self.d.tick(self.broker, self.s, self.p, lambda:False)

    def test_15_seconds_only_after_entry_and_single_request(self):
        with patch("timed_demo.time.monotonic", return_value=100) as clock:
            self.assertIsNone(self.d.view()["left"])
            self.d.claim()
            self.assertFalse(self.tick())
            self.assertEqual(self.d.view()["left"],15)
            clock.return_value = 114.99
            self.assertFalse(self.tick())
            clock.return_value = 115
            self.d.command(self.d.key, ID, "close_demo")
            self.assertTrue(self.tick())
            self.assertFalse(self.tick())
            self.assertEqual(self.d.view()["timing"], [100,115,None])
            self.close.assert_called_once()

    def test_early_no_retry_on_lost_reply(self):
        self.d.claim()
        self.tick()
        self.d.command(self.d.key, ID, "close_demo")
        self.close.side_effect = ValueError()
        with self.assertRaises(ValueError):
            self.tick()
        self.assertFalse(self.tick())
        self.close.assert_called_once()

    def test_cancel_and_session_token(self):
        self.assertEqual(len(self.d.view()["message"].splitlines()),7)
        for key, identity in (("",ID),(self.d.key,"other")):
            with self.assertRaises(ValueError):
                self.d.command(key,identity,"cancel_demo")
        self.d.command(self.d.key,ID,"cancel_demo")
        with self.assertRaises(ValueError):
            self.d.claim()
        self.assertFalse(self.d.view()["message"])

    def test_changed_ticket_volume_tag_side_id_and_interruption(self):
        self.d.claim()
        self.tick()
        self.d.command(self.d.key, ID,"close_demo")
        for item, name, value in [(self.p,"ticket",8),(self.p,"identifier",4),(self.p,"volume",.02),
                                  (self.p,"comment","wrong"),(self.s,"side","SELL"),(self.s,"signal_id","other")]:
            with patch.object(item,name,value), self.assertRaises(ValueError):
                self.tick()
        with self.assertRaises(ValueError):
            self.d.tick(self.broker,self.s,self.p,lambda:True)
        self.close.assert_not_called()

    def exit(self, *, sl=False, volume=.01, foreign=False, extra=False):
        self.d.claim()
        entry = Obj(entry=td.mt5.DEAL_ENTRY_IN,ticket=2,order=1,comment="tag",position_id=3,volume=.01)
        out = Obj(entry=td.mt5.DEAL_ENTRY_OUT,ticket=8,order=7,price=3112,position_id=4 if foreign else 3,volume=volume)
        now = [0]
        def advance(_):
            now[0] += 1
        def positions():
            if now[0] >= (1 if sl else 16):
                return ()
            return (self.p,self.p) if extra else (self.p,)
        with patch("agent_demo.time.monotonic",side_effect=lambda:now[0]), patch("agent_demo.time.sleep",advance), \
                patch.object(td.mt5,"positions_get", side_effect=positions), patch.object(td.mt5,"orders_get",return_value=()), \
                patch.object(td.mt5,"history_deals_get",side_effect=lambda position: (entry,) if positions() else (entry,out)), \
                contextlib.redirect_stdout(io.StringIO()):
            agent_demo.verify_exit(self.broker,self.s,"order=1 deal=2 position=3 ",lambda:False,guided=self.d)

    def test_automatic_no_immediate_cli_close(self):
        self.exit()
        self.assertEqual(self.d.view()["timing"],[0,15,16])
        self.close.assert_called_once()

    def test_automatic_sl_tp(self):
        self.exit(sl=True)
        self.close.assert_not_called()
        self.assertEqual(self.d.closed,1)

    def test_partial_and_unrelated_exit_or_extra_position(self):
        for opts in [dict(sl=True,volume=.005),dict(sl=True,foreign=True),dict(extra=True)]:
            self.d = td.TimedDemo(self.state, ID, "test")
            self.d.publish(MSG)
            with self.assertRaises(ValueError):
                self.exit(**opts)
            self.assertIsNone(self.d.closed)
        self.close.assert_not_called()

    def test_no_pass_without_both_lines_and_close_proof(self):
        for proof,closed,result in [("CLOSED 3",1,"review"), ("PASS 1/1",1,"review"),
                                    ("CLOSED 3\nPASS 1/1: BUY 0.01 closed, positions=0 orders=0",1,"passed"),
                                    ("CLOSED 3\nPASS 1/1: BUY 0.01 closed, positions=0 orders=0",None,"review")]:
            self.d.closed = closed
            with patch.object(agent_demo,"run",side_effect=lambda *a,**kw:print(proof)):
                self.d.run()
            self.assertEqual(self.d.phase,result)

    def test_stale_probe_reject_and_reentry_blocked(self):
        b = object.__new__(bridge.Bridge)
        b.serving, b.worker, b.demo = True, None, None
        b.test_id, b.test_identity, b.since = "test",ID,1
        b.tunnel, b.saved_probe = "ready","test"
        msg = dict(action="demo_once", identity=ID, test_id="test",confirmed=True)
        with patch("bridge.STOP",Mock()), patch("bridge.TimedDemo") as demo, patch("bridge.receipt",return_value="ok"), \
                patch("bridge.receiver.check_tunnel",return_value="ready"), patch("bridge.setup.prestart"):
            with self.assertRaises(ValueError):
                b.handle(msg)
            b.link, b.address = Mock(), "mock"
            b.since = bridge.time.time()
            with patch.object(b,"demo_connected",return_value=False):
                self.assertEqual(b.handle(msg),{"pending":True})
                self.assertEqual(b.test_id,"test")
                demo.assert_not_called()
            b.handle(msg)
            for action in ("demo_once","preview","start","switch_account","receive"):
                with self.assertRaises(ValueError):
                    b.handle(dict(msg,action=action))
            demo.return_value.thread.start.assert_called_once()
            self.assertFalse(b.test_id)

    def test_per_form_only_verified_and_same_identity_after_24h(self):
        def simulate(kind,expected_identity,on_pass,before_form):
            self.assertEqual(expected_identity,ID)
            for name in service.FORMS:
                before_form(name)
                if name=="SELL STOP":
                    raise ValueError("stopped")
                on_pass(name)
        with patch("mac_service.guard"),patch("preview_orders.run",side_effect=simulate),patch.object(td.mt5,"shutdown"):
            with self.assertRaisesRegex(ValueError,"3/4"):
                service.preview(self.state,ID,"all")
        self.assertEqual(service.progress(self.state,ID)["count"],3)
        self.assertEqual(service.progress(self.state,"c"*64)["count"],0)
        with patch("time.time",return_value=td.time.time()+86401):
            self.assertEqual(service.progress(self.state,ID)["count"],3)

    def test_chart_pinned_before_demo(self):
        with patch("mac_service.configured_target",return_value=Obj(identity=ID,terminal="a",account_type="demo")), \
                patch("mac_service.terminal_windows",return_value={"a":1}) as wins, \
                patch("win32gui.GetWindowText",return_value="demo [GOLD,M3]") as title:
            service.demo_chart(self.state,ID)
            for windows, chart in [({"a":1,"b":2},"[GOLD,M3]"),({"a":1},"[GOLD,H1]"),({},"")]:
                wins.return_value, title.return_value = windows, chart
                with self.assertRaises(ValueError):
                    service.demo_chart(self.state,ID)

    def test_report_requires_matching_current_account(self):
        b = object.__new__(bridge.Bridge)
        s = Obj(terminal=Obj(identity=ID,issue=""))
        msg = dict(action="report",identity=ID,offset=0,period="week")
        with patch.object(bridge.bot_status,"inspect_state",return_value=s), patch.object(bridge,"DB",self.state/"missing"):
            result=b.handle(msg)
            self.assertIn("ทั้งหมด 0",result["totals"])
            self.assertIn("ยังไม่มีสัญญาณ",result["body"])
            self.assertIsNone(b.handle(dict(msg,identity="b"*64)))
            s.terminal.issue="verify"
            self.assertIsNone(b.handle(msg))

    def test_price_edges(self):
        for side in ("BUY","SELL"):
            for delta in (-3,199,200,201):
                price=Decimal("3100")+Decimal(delta if side=="BUY" else -delta)/100
                edge=EntryPrice.compare(side,Decimal("3100"),price,price,Decimal("0.01"))
                if delta<=200:
                    edge.check(DEFAULT_MAX_ADVERSE_POINTS)
                else:
                    with self.assertRaises(ValueError):
                        edge.check(DEFAULT_MAX_ADVERSE_POINTS)


    def test_offline_webhook_to_demo_round_and_exit_proof(self):
        """Real parser, WSGI receiver, SQLite claim, worker and countdown with simulated broker."""
        from datetime import datetime, timezone
        from contextlib import nullcontext
        import io
        import time
        import agent_demo as agent
        import planb_order_once as one
        import mt5_screen as screen
        import receiver
        from demo_target import DemoTarget
        from signals import Journal
        import tempfile
        from timed_demo import BUY_MESSAGE
        sandbox = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (sandbox/"mt5-worker.stop").touch()
        target = DemoTarget(123,sandbox/"terminal64.exe")
        self.enterContext(patch.dict("os.environ", NONG_ZUUS_MAC="1"))
        for module in (agent, one):
            self.enterContext(patch.object(module,"STATE",sandbox))
            self.enterContext(patch.object(module,"prevent_idle_sleep",side_effect=nullcontext))
            self.enterContext(patch.object(module,"use_desktop_target",return_value=target))
        self.enterContext(patch.object(one,"TradingClock"))
        probe = "tv-test-000000000000000001"
        self.guided = td.TimedDemo(sandbox, target.identity, probe)
        self.enterContext(patch("demo_trade.ready"))
        self.enterContext(patch("timed_demo.local_target", return_value=target))
        self.row = self.p
        self.row.identifier = 21
        self.positions = self.enterContext(patch.object(screen.mt5,"positions_get"))
        self.enterContext(patch.object(screen.mt5,"orders_get",return_value=()))
        self.clock = self.enterContext(patch("time.monotonic",return_value=1))
        self.enterContext(patch.object(agent,"DemoTerminal",return_value=self.broker))
        self.enterContext(patch.object(screen,"DemoTerminal",return_value=self.broker))
        self.enterContext(patch.object(screen.mt5,"shutdown"))
        self.enterContext(patch.object(screen.mt5,"symbol_info",return_value=Obj(trade_tick_size=.01)))
        self.enterContext(patch.object(one,"build_opener")).return_value.open.return_value.__enter__.return_value = \
            io.BytesIO(b'{"service":"mt5-demo-receiver","result":"online","mode":"record-only","planb_order_test":1}')
        form = self.enterContext(patch.object(screen,"OrderForm")).return_value
        tick = Obj(bid=3000.0,ask=3000.1)
        self.broker.quote.return_value = tick
        self.broker.validate.return_value = tick,.01
        self.broker.confirm.return_value = "order=10 deal=12 position=21 lots=0.01"
        self.positions.return_value = ()
        api = screen.mt5
        history = self.enterContext(patch.object(api,"history_deals_get"))
        def submit(signal, before_dispatch):
            before_dispatch()
            self.row.comment = signal.tag
            self.positions.return_value = (self.row,)
            history.return_value = (
                Obj(ticket=12,order=10,position_id=21,comment=signal.tag,volume=.01,entry=api.DEAL_ENTRY_IN),
                Obj(ticket=14,order=13,position_id=21,volume=.01,entry=api.DEAL_ENTRY_OUT,price=3000))
        form.click.side_effect = submit
        def close(*args):
            self.positions.return_value = ()
            return Mock()
        self.close.side_effect = close
        def sleep(seconds):
            self.clock.return_value += seconds
        self.enterContext(patch.object(time,"sleep",side_effect=sleep))
        callback = Mock()
        app = receiver.application(sandbox,on_probe=callback)
        def post(message,media):
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            body = message.replace("{{ticker}}","XAUUSD").replace("{{timenow}}",stamp).replace("{{close}}","3000").encode()
            env = {"HTTP_HOST":"test.invalid","PATH_INFO":receiver.route(sandbox),"REMOTE_ADDR":min(receiver.SENDERS),
                   "wsgi.url_scheme":"https","REQUEST_METHOD":"POST","CONTENT_TYPE":media,
                   "CONTENT_LENGTH":str(len(body)),"wsgi.input":io.BytesIO(body)}
            codes = []
            response = b"".join(app(env,lambda code,h:codes.append(code)))
            self.assertEqual(codes,["200 OK"],response)
        probe = "tv-test-000000000000000001"
        post('{"event":"TEST","signal_id":"'+probe+'","sent_at":"{{timenow}}"}',"application/json")
        post('{"event":"TEST","signal_id":"'+probe+'","sent_at":"{{timenow}}"}',"application/json")
        callback.assert_called_once_with("test.invalid", receiver.route(sandbox))
        self.assertTrue(bridge.receipt(sandbox/"alerts.sqlite3",probe,0))
        messages = []
        def output(*args,**kwargs):
            line = " ".join(map(str,args))
            messages.append(line)
            if line.startswith("BUY SIGNAL:"):
                self.assertRegex(line,BUY_MESSAGE)
                self.assertIn("Entry: 3000.1\n",line)
                self.assertNotIn("{{close}}",line)
                post(line,"text/plain")
                post(line,"text/plain")
        with patch("builtins.print",side_effect=output):
            agent.run(probe,expected_identity=target.identity,guided=self.guided)
        form.click.assert_called_once()
        self.close.assert_called_once()
        self.assertGreaterEqual(self.guided.requested-self.guided.started,15)
        self.assertGreaterEqual(self.guided.closed,self.guided.requested)
        self.assertTrue(messages[-1].startswith("PASS 1/1"))
        callback.assert_called_once()
        self.assertEqual(Journal(sandbox/"alerts.sqlite3").recent()[0]["status"],"filled")
        with self.assertRaisesRegex(ValueError,"already used"):
            agent.run(probe,expected_identity=target.identity,guided=self.guided)

    def test_retry_never_authorizes_or_replays_a_demo(self):
        b = object.__new__(bridge.Bridge)
        b.test_id, b.worker, b.demo, b.outage = "live", None, None, None
        with patch("bridge.time.monotonic", side_effect=[0,20,25,86]):
            b.update_tunnel("unavailable")
            self.assertEqual(b.tunnel, "retrying")
            self.assertFalse(b.demo_connected())
            b.update_tunnel("unavailable")
            b.update_tunnel("ready")
            self.assertIsNone(b.outage)
            b.update_tunnel("url-changed")
            self.assertEqual(b.tunnel,"url-changed")
            b.demo = Mock()
            b.update_tunnel("unavailable")
            b.demo.command.assert_not_called()
            self.d.connected = b.demo_connected
            with self.assertRaisesRegex(ValueError,"connection"):
                self.d.claim()
            b.update_tunnel("unavailable")
            self.assertEqual(b.tunnel, "unavailable")
            b.demo.command.assert_called_once()
        b.worker = Mock()
        b.update_tunnel("unavailable")
        self.assertEqual(b.tunnel, "unavailable")

    def test_native_health_nonce_is_single_use_and_exact(self):
        def respond(msg):
            self.assertEqual(msg["action"], "record_health")
            health.answer(dict(nonce="old", ok=True))
            health.answer(dict(nonce=msg["nonce"], ok=False))
            health.answer(dict(nonce=msg["nonce"], ok=True))
        health = bridge.PanelHealth(respond)
        self.assertFalse(health.check())
        self.assertFalse(health.pending)
        health.emit = lambda msg: health.answer(dict(nonce=msg["nonce"], ok=True))
        self.assertTrue(health.check())

    def test_native_route_must_match_before_and_after(self):
        b = object.__new__(bridge.Bridge)
        b.panel_health = Mock()
        b.closed = bridge.threading.Event()
        b.address = "https://example.invalid"
        with patch("bridge.receiver.receiver_public_url",return_value=b.address) as url, \
                patch("bridge.receiver.saved_route_status", return_value="ready") as route:
            self.assertEqual(b.recording_health(), "ready")
            route.side_effect = ["ready","url-changed"]
            self.assertEqual(b.recording_health(),"url-changed")
            route.side_effect = None
            b.panel_health.check.return_value = False
            self.assertEqual(b.recording_health(),"unavailable")
            url.return_value = "https://changed.invalid"
            self.assertEqual(b.recording_health(),"url-changed")
            self.assertEqual(b.panel_health.check.call_count, 3)

    def test_signal_requires_fresh_https_and_stop_after_transient_fault(self):
        b = object.__new__(bridge.Bridge)
        b.tunnel = "retrying"
        with patch("bridge.STOP") as stop, patch("bridge.receiver.check_tunnel") as check, patch("bridge.time.sleep"):
            stop.is_file.return_value = True
            self.assertFalse(b.demo_connected())
            check.assert_not_called()
            check.side_effect = ["unavailable","ready"]
            self.assertTrue(b.demo_connected(on_signal=True))
            check.side_effect = ["url-changed","ready"]
            self.assertFalse(b.demo_connected(on_signal=True))
            self.assertEqual(check.call_count,3)
            check.side_effect = ["unavailable"] * 3
            self.assertFalse(b.demo_connected(on_signal=True))
            stop.is_file.side_effect = [True, False]
            check.side_effect = ["ready"]
            self.assertFalse(b.demo_connected(on_signal=True))

    def test_cli_probe_bound_to_pinned_demo_and_original_route(self):
        self.state.mkdir()
        stop = self.state / "mt5-worker.stop"
        stop.touch()
        route = service.receiver.route(self.state)
        url = self.state / "webhook-url.txt"
        url.write_text("https://one.invalid"+route)
        demo = Obj(account_type="demo", identity=ID)
        active = Obj(issue="", real=False, identity=ID)
        with patch.object(service, "configured_target",return_value=demo), \
             patch.object(service.bot_status,"mt5_status",return_value=active):
            record = service.cli_recorder(self.state)
            self.assertFalse(record("wrong.invalid",route))
            self.assertFalse(record("one.invalid",route+"changed"))
            active.real = True
            self.assertFalse(record("one.invalid",route))
            active.real = False
            self.assertFalse(service.progress(self.state, ID)["tested"])
            self.assertTrue(record("one.invalid",route))
            result = service.progress(self.state, ID)
            self.assertTrue(result["tested"] and result["cli"])
            self.assertFalse(service.progress(self.state,"b"*64)["tested"])
            self.assertFalse(result["times"].get("demo"))
            url.write_text("https://two.invalid"+route)
            self.assertFalse(record("one.invalid",route))
            self.assertFalse(service.progress(self.state, ID)["tested"])
            stop.unlink()
            self.assertFalse(record("one.invalid",route))

    def test_priced_test_is_still_a_probe_only(self):
        from receiver import Probe
        from datetime import datetime, timezone
        fields = dict(event="TEST",signal_id="test-mt5",sent_at=datetime.now(timezone.utc).isoformat())
        self.assertIsInstance(Probe.parse(fields), Probe)
        data = dict(fields, entry="3000.15",sl="2994",tp="3006.15")
        msg = Probe.parse(data)
        self.assertIsInstance(msg,Probe)
        self.assertEqual((msg.entry,msg.sl,msg.tp),("3000.15","2994","3006.15"))
        for bad in (dict(fields,entry="3000"),dict(data,tp="2999"),dict(data,sl="nan"),
                    dict(data,side="BUY"),dict(data,lots="0.01")):
            with self.assertRaises(ValueError):
                Probe.parse(bad)

    def test_test_price_only_uses_new_mt5_quote(self):
        from contextlib import nullcontext
        terminal = self.enterContext(patch("mt5_screen.DemoTerminal")).return_value
        terminal.quote.return_value = Obj(bid=3000.0,ask=3000.15)
        self.enterContext(patch("demo_target.use_desktop_target",return_value=Obj(identity=ID)))
        self.enterContext(patch("mt5_worker.worker_lock",return_value=nullcontext()))
        guard = self.enterContext(patch("mac_service.guard"))
        self.enterContext(patch.object(service.mt5,"symbol_info",return_value=Obj(trade_tick_size=.01)))
        self.enterContext(patch.object(service.mt5,"shutdown"))
        prices = service.quote_test(self.state,ID)
        terminal.quote.assert_called_once_with(4,require_new=True)
        self.assertEqual(prices,dict(entry="3000.15",sl="2994.00",tp="3006.15"))
        self.assertEqual(guard.call_count,2)
        terminal.quote.side_effect=ValueError("stale quote")
        with self.assertRaises(ValueError):
            service.quote_test(self.state,ID)

    def test_legacy_cli_only_provides_history(self):
        import sqlite3
        self.state.mkdir()
        with contextlib.closing(sqlite3.connect(self.state/"alerts.sqlite3")) as db:
            db.executescript("""CREATE TABLE agent_demo_runs(test_id TEXT PRIMARY KEY);
                CREATE TABLE signals (id, payload, mode, status, updated);
                INSERT INTO agent_demo_runs VALUES('old');
                INSERT INTO signals VALUES('old','{"event":"TEST"}','capture','recorded',100);""")
        self.assertEqual(service.previous_probe(self.state),100)
        self.assertFalse(service.progress(self.state,ID)["tested"])

    def test_test_receipt_scoped_to_installation_account_url_and_route(self):
        self.state.mkdir()
        route = self.state/"route.key"
        url = self.state/"webhook-url.txt"
        route.write_text("route-1")
        url.write_text("https://one.invalid")
        service.History(self.state,ID).save(("test",))
        self.assertFalse(service.progress(self.state,ID)["tested"])
        self.assertTrue(service.test_proof(self.state, ID).save(("test",)))
        self.assertTrue(service.progress(self.state,ID)["tested"])
        self.assertFalse(service.progress(self.state,"c"*64)["tested"])
        url.write_text("https://two.invalid")
        self.assertFalse(service.progress(self.state,ID)["tested"])
        url.write_text("https://one.invalid")
        route.write_text("route-2")
        self.assertFalse(service.progress(self.state,ID)["tested"])

    def test_upgrade_keeps_same_route_after_abandoned_retest(self):
        import json
        self.state.mkdir()
        (self.state/"route.key").write_text("example")
        (self.state/"webhook-url.txt").write_text("https://example.invalid")
        proof = service.test_proof(self.state, ID)
        def legacy(version, name, data):
            directory = self.state.parent/"setup-history"/version
            directory.mkdir(parents=True, exist_ok=True)
            (directory/name).write_text(json.dumps(data))
        legacy("2.0.3", proof.path.name, {"test":100, "secret":2})
        legacy("2.0.6", proof.path.name, {})
        legacy("2.0.3", ID+".json", {"demo":105})
        legacy("2.0.6", ID+".json", dict.fromkeys(service.FORMS, 110))
        p = service.progress(self.state, ID)
        self.assertEqual((p["tested_at"],p["count"],p["times"]["demo"]), (100,4,105))
        self.assertFalse(p["fresh"])
        self.assertFalse(proof.path.exists())
        self.assertFalse(service.progress(self.state, "c"*64)["tested"])
        h = service.History(self.state, ID)
        self.assertTrue(h.save(clear=("SELL",)))
        self.assertEqual(service.progress(self.state, ID)["count"], 3)
        legacy("2.0.9", ID+".json", dict.fromkeys(service.FORMS, 120))
        self.assertEqual(service.progress(self.state, ID)["count"], 3)
        (self.state/"webhook-url.txt").write_text("https://changed.invalid")
        self.assertFalse(service.progress(self.state, ID)["tested"])

    def test_daily_prestart_requires_proof_and_does_not_demand_real_rehearsal(self):
        state = Obj(terminal=Obj(real=True), configured=True)
        with patch.object(service,"guard",return_value=state), \
                patch.object(service.bot_status,"clock_status",return_value=(1,"ok")), \
                patch.object(service,"terminal_checks",return_value=(True,False,False)) as checks, \
                patch.object(service,"progress",return_value=dict(fresh=["system"],tested=False,count=0)) as progress:
            with self.assertRaisesRegex(ValueError,"TEST"):
                service.prestart(self.state,ID,"record-only")
            checks.assert_not_called()
            progress.return_value["tested"] = True
            service.prestart(self.state,ID,"record-only")
            state.terminal.real = False
            with self.assertRaisesRegex(ValueError,"4"):
                service.prestart(self.state,ID,"record-only")
            progress.return_value.update(fresh=[], count=4)
            service.prestart(self.state,ID,"record-only")
            self.assertEqual(checks.call_count, 2)
            checks.return_value = (False, True, False)
            with self.assertRaisesRegex(ValueError, "GOLD"):
                service.prestart(self.state,ID,"record-only")

    def test_diagnostics_split_api_flat_and_price_without_secrets(self):
        terminal=Obj(real=False,issue="",identity=ID,account="secret")
        s=Obj(mode="stopped",stop_set=True,health="offline",terminal=terminal,details={})
        data=dict(mac=True,token=True,ngrok=True,version=service.VERSION)
        with patch("mac_service.bot_status.inspect_state",return_value=s), \
                patch("mac_service.bot_status.clock_status",return_value=(1,"secret")), \
                patch("mac_service.terminal_checks",return_value=(True,False,False)):
            report=service.diagnose(self.state,ID,data,False)
        rows={r[0]:r[1] for r in report["rows"]}
        self.assertEqual(rows["ราคา GOLD"],"ผ่าน")
        self.assertEqual(rows["เดโม"],"รอ")
        self.assertEqual(rows["จัดการไม้"],"รอ")
        self.assertNotIn(ID,str(report["rows"]))
        self.assertNotIn("secret",str(report["rows"]))
        self.assertIn("system",service.progress(self.state,ID)["fresh"])
        with patch("mac_service.bot_status.inspect_state",return_value=s), \
                patch("mac_service.bot_status.clock_status",return_value=(2,"wrong")), \
                patch("mac_service.terminal_checks",return_value=(True,False,False)):
            service.diagnose(self.state,ID,data,False)
        self.assertNotIn("system",service.progress(self.state,ID)["fresh"])

    def test_mac_clock_valid_echo_wrong_echo_and_delay(self):
        import wine_clock
        with patch("wine_clock.socket.socket") as socket,patch("wine_clock.time.time") as clock:
            client=socket.return_value.__enter__.return_value
            def reply(length):
                stamp=client.send.call_args.args[0][-8:]
                return bytes([36,2])+bytes(22)+stamp*3
            client.recv.side_effect=reply
            clock.side_effect=[1000,1000,1000,1002,1002,1002,1000,1002,1002,1004,1000,1000]
            self.assertAlmostEqual(wine_clock.sample(),0)
            self.assertAlmostEqual(wine_clock.sample(),0)
            with self.assertRaises(ValueError):
                wine_clock.sample()
            client.recv.side_effect=lambda _:bytes(48)
            with self.assertRaises(ValueError):
                wine_clock.sample()
