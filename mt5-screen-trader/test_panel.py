"""Offline desktop acceptance checks. No real terminal, desktop shortcuts or trade requests."""
from contextlib import closing
from dataclasses import replace
import os
from pathlib import Path
import subprocess
import tempfile
import time
import panel_state
from types import SimpleNamespace as Obj
from unittest import TestCase
from unittest.mock import Mock, patch

import MetaTrader5 as mt5
import activity
from bot_status import TerminalStatus, Snapshot
from panel_state import control, counts, connection, help_text, last_order, latest_signal, run_control
import planb
from signals import Journal, Signal


class PanelTest(TestCase):
    def setUp(self):
        self.account = "d" * 64
        self.clock = (1, "ผ่าน")
        self.s = Snapshot("stopped", TerminalStatus("", "เดโม ••••1234", False, self.account),
                          {}, configured=True, stop_token="none", session="b"*32)

    def test_windows_report_navigation_uses_the_same_account_and_discards_late_data(self):
        import desktop_panel as ui
        import entry_report
        from concurrent.futures import Future
        p = object.__new__(ui.Panel)
        p.s = self.s
        p.pool = Mock()
        jobs, callbacks, buttons = [], [], {}
        def submit(fn, path, snapshot, period, offset):
            self.assertIs(fn, entry_report.view)
            self.assertEqual(snapshot.terminal.identity,self.account)
            future = Future()
            jobs.append((period,offset,future))
            return future
        def btn(row, **kwargs):
            buttons[kwargs["text"]] = kwargs["command"]
            return Mock()
        p.pool.submit.side_effect=submit
        w, box = Mock(), Mock()
        w.after.side_effect=lambda ms,func:callbacks.append(func)
        with patch.object(ui,"tk") as tk:
            tk.Button.side_effect=btn
            p.report_tabs(w,Mock(),box)
            buttons["รายสัปดาห์"]()
            buttons["ก่อนหน้า"]()
            self.assertEqual([(k,n) for k,n,_ in jobs],[("day",0),("week",0),("week",1)])
            for i,(_,_,job) in enumerate(jobs):
                job.set_result(dict(title="period",totals="3",body="report"+str(i)))
            for callback in callbacks:
                callback()
            box.insert.assert_called_with("end","report2")
            self.assertNotIn("report0",str(box.insert.call_args_list))
            buttons["ถัดไป"]()
            p.s=replace(self.s,terminal=TerminalStatus("changed"))
            callbacks[-1]()
            w.destroy.assert_called_once()

    def test_calendar_reports_filter_account_and_count_all_entries_not_notifications(self):
        import json
        import entry_report as reports
        from datetime import datetime
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        j = Journal(root/"alerts.sqlite3")
        monday = datetime(2026, 12, 14, tzinfo=reports.THAI).timestamp()
        day = monday + 4*86400
        with closing(j.connect()) as db, db:
            def sample(key, timestamp, status, note="", account=self.account):
                payload = json.dumps(dict(side="SELL",lots="0.02",entry="3000"))
                db.execute("INSERT INTO signals VALUES(?,?,?,?,?,?)",(key,payload,"demo",status,note,timestamp))
                db.execute("INSERT INTO desktop_events VALUES(NULL,?,?,?,?,NULL)",("round",account,timestamp,key))
            sample("sunday", monday-1, "filled")
            sample("monday", monday, "filled")
            sample("previous", day-1, "skipped", "signal_expired")
            sample("entered",day,"filled")
            sample("tomorrow",day+86400,"filled")
            sample("other",day,"filled",account="a"*64)
            sample("missing",day,"uncertain","private raw data")
            sample("rejected",day,"rejected","signal_in_future")
            sample("record",day,"recorded","clock paused")
            for n in range(31):
                sample(str(n),day+n,"skipped","entry price moved beyond limit: quote=2997.99 "
                       "adverse_points=201 limit=200 spread_points=9 entry=3000 secret")
            db.execute("CREATE TABLE planb_receipts(id INTEGER PRIMARY KEY,received_utc REAL,event_json TEXT)")
            for index,stage in enumerate(("FILLED","STOP_LOSS_HIT","CANCEL","BREAKEVEN","TAKE_PROFIT_HIT","PREP","SIGNAL")):
                db.execute("INSERT INTO planb_receipts VALUES(?,?,?)",(index,day,json.dumps(dict(stage=stage,side="BUY"))))
                db.execute("INSERT INTO desktop_events VALUES(NULL,?,?,?,NULL,?)",("round",self.account,day,index))
        def get(period, offset=0):
            return reports.report(j.path,self.account,period,offset,now=day+3600)
        report = get("day")
        self.assertEqual(report["title"],"18/12/2026")
        self.assertEqual([report[k] for k in ("total","entered","missed","waiting")],[37,1,34,2])
        self.assertEqual(report["reasons"][0],("ราคาเกินเกณฑ์",31))
        self.assertEqual(sum(n for _,n in report["reasons"]),report["missed"])
        totals, body = reports.lines(report)
        self.assertIn("เกิน 1 จุด",body)
        self.assertIn("รอผล 2",totals)
        self.assertNotIn("secret",body)
        self.assertNotIn("private",body)
        self.assertNotIn(self.account,body)
        self.assertEqual(get("day",1)["total"],1)
        self.assertEqual(get("week")["title"], "14/12/2026 – 20/12/2026")
        self.assertEqual(get("week")["total"],39)
        self.assertEqual(get("week",1)["total"],1)
        self.assertEqual(get("week",2)["total"],0)
        self.assertIsNone(get("week",-1))
        self.assertIsNone(reports.report(j.path,"","day"))
        (root/"bad").write_bytes(b"invalid database")
        self.assertIsNone(reports.report(root/"bad",self.account,"day"))

    def test_pending_summary_requires_confirmed_broker_outcome(self):
        import json
        import entry_report as reports
        j = Journal(Path(self.enterContext(tempfile.TemporaryDirectory()))/"log.sqlite3")
        stamp = time.time()
        with closing(j.connect()) as db, db:
            db.execute("CREATE TABLE planb_receipts(id INTEGER PRIMARY KEY,received_utc REAL,event_json TEXT)")
            db.execute("CREATE TABLE desktop_pending(receipt INTEGER,account_key TEXT,status TEXT,note TEXT)")
            for key in range(1,7):
                db.execute("INSERT INTO planb_receipts VALUES(?,?,?)",(key,stamp,json.dumps(dict(stage="PREP",side="SELL"))))
                db.execute("INSERT INTO desktop_events VALUES(?,?,?,?,NULL,?)",(key,"round",self.account,stamp,key))
                db.execute("INSERT INTO desktop_pending VALUES(?,?,'placed',?)",(key,self.account,str(key)))
        events = activity.read_events(j.path,self.account)
        self.assertEqual(reports.report(j.path,self.account,"day",now=stamp)["waiting"],6)
        for event, state in zip(events,("open","closed","waiting","canceled","expired","failed")):
            activity.remember_pending(j.path,self.account,event,state)
        report = reports.report(j.path,self.account,"day",now=stamp)
        self.assertEqual([report[k] for k in ("total","entered","missed","waiting")],[6,2,3,1])
        self.assertIn("จับคู่แล้ว",panel_state.entry_result(activity.read_events(j.path,self.account)[0]))
        self.assertEqual(reports.report(j.path,"x"*64,"day",now=stamp)["total"],0)
        # The older waiting order (ticket 4) can expire after later entries.
        api = Mock()
        api.ORDER_STATE_EXPIRED = 2
        api.history_orders_get.return_value = [Obj(symbol="GOLD",ticket=4,state=2)]
        api.positions_get.return_value = api.orders_get.return_value = ()
        activity.update_book(api, Mock(symbol="GOLD"), j.path, dict(account_key=self.account))
        self.assertEqual(reports.report(j.path,self.account,"day",now=stamp)["missed"],4)
        api.history_orders_get.return_value = [Obj(symbol="GOLD",ticket=4,state=2,volume_initial=.1,volume_current=.04)]
        self.assertEqual(activity.reconcile(api,events[2],(),()),"partial")

    def test_fails_closed_and_allows_stop_during_start(self):
        self.assertEqual(control(self.s, self.clock)[0], "Start")
        self.assertFalse(control(self.s, None)[0])
        self.assertFalse(control(self.s, (2,"ผิด"))[0])
        self.assertFalse(control(replace(self.s, configured=False), self.clock)[0])
        self.assertFalse(control(replace(self.s, terminal=TerminalStatus("ปิดอยู่")), self.clock)[0])
        self.assertEqual(control(self.s, self.clock, starting=True)[0], "Stop")
        self.assertEqual(control(replace(self.s, mode="running"), self.clock, starting=True),
                         ("Stop", "หยุดทำงาน"))
        for mode in ("running", "starting", "confirming", "unknown", "clock-paused", "review"):
            s = replace(self.s, mode=mode)
            self.assertEqual(control(s, None)[0], "Stop")
            self.assertFalse(control(s, None, stopping=True)[0])
        self.assertEqual(control(replace(self.s, health="record-only"), self.clock)[0], "Stop")

    def test_control_preserves_account_and_stop_marker(self):
        with patch("panel_state.subprocess.run", return_value=Obj(returncode=0)) as run:
            run_control("Start", self.s)
            self.assertEqual(run.call_args.kwargs["env"]["NONG_ZUUS_EXPECTED_ACCOUNT"], self.account)
            self.assertEqual(run.call_args.kwargs["env"]["NONG_ZUUS_EXPECTED_STOP"], "none")
            self.assertEqual(run.call_args.kwargs["env"]["PSMODULEPATH"],
                             str(run.call_args.args[0][0].parent / "Modules"))
            self.assertEqual(run.call_args.kwargs["stdout"], subprocess.DEVNULL)
            self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)
            self.assertEqual(run.call_args.args[0][-3:], ["-Action", "Start", "-Quiet"])
            run_control("Stop", self.s)
            self.assertEqual(run.call_args.args[0][-3:], ["-Action", "Stop", "-Quiet"])
            with self.assertRaises(ValueError):
                run_control("Install", self.s)

    def test_status_and_help_have_no_secrets_or_false_ready(self):
        s = replace(self.s, mode="running", health="demo", details={"reason":"secret"})
        ready = "พร้อมรับสัญญาณ"
        self.assertEqual(connection(s, "ready"), ready)
        self.assertNotEqual(connection(replace(s, health="live"), "ready"), ready)
        self.assertNotEqual(connection(s, "unavailable"), ready)
        text = help_text(s, self.clock, "ready")
        for value in ("1234", self.account, "secret"):
            self.assertNotIn(value, text)

    def test_notice_and_copy_only_cover_current_session(self):
        now = time.time()
        prep = activity.Event(3, self.s.session, now, "SELL STOP", "ข้าม • ระยะไม่พอ",
                              stage="PREP", status="skipped", points="ขาด 12 จุด", prices="Bid 3000.08")
        chart = activity.Event(2, self.s.session, now-2, "BUY STOP", "กราฟแจ้ง FILLED", stage="FILLED")
        s = replace(self.s, mode="running", events=(prep, chart), entry=prep)
        self.assertIn("FILLED", panel_state.chart_notice(s))
        self.assertIn("ขาด 12 จุด", panel_state.latest_entry(s))
        self.assertIn("Bid 3000.08", help_text(s, self.clock, "ready"))
        s = replace(s, session="new")
        self.assertFalse(panel_state.chart_notice(s))
        self.assertNotIn("3000.08", help_text(s, self.clock, "ready"))
        self.assertEqual(activity.pending_details('{"first":["secret",2,3]}', {}), ("", ""))
        self.assertIn("รุ่นเก่า", activity.reason_text("stop entry crossed or too close to quote"))

    def test_counts_unknown_and_stale_never_zero(self):
        s = replace(self.s, mode="running", details=dict(orders=None, positions=0, book_time=time.time()))
        self.assertFalse(counts(s))
        s.details["orders"] = 2
        self.assertIn("รอราคา 2", counts(s))
        s.details["book_time"] -= 20
        self.assertFalse(counts(s))
        self.assertIn("ณ ", counts(replace(s, mode="stopped")))

    def test_cancel_hint_needs_a_fresh_book_after_the_message(self):
        now = time.time()
        event = activity.Event(2, self.s.session, now - 1, "SELL", activity.OBSERVATIONS["CANCEL"])
        s = replace(self.s, mode="running", events=[event],
                    details=dict(orders=0, positions=1, book_time=now))
        self.assertIn("ไม่มีไม้รอราคา", latest_signal(s))
        self.assertNotIn("ยกเลิกแล้ว", latest_signal(s))
        for stamp, orders in ((now - 2, 0), (now, 1), (now, None)):
            s.details.update(book_time=stamp, orders=orders)
            self.assertIn("ใน MT5 เอง", latest_signal(s))

    def test_manual_version_check_only_accepts_release_metadata(self):
        import releases
        with patch("releases.urlopen") as request:
            response = request.return_value.__enter__.return_value
            response.geturl.return_value = releases.LATEST
            for bad in (b"999.0.0", b"not a release", b'{"tag_name":"bad"}'):
                response.read.return_value = bad
                self.assertIn("ตรวจรุ่นไม่ได้", panel_state.check_version()[0])

    def test_matching_order_summarized_only_once(self):
        event = activity.Event(7, self.s.session, time.time(), "BUY", "placed", 55)
        s = replace(self.s, mode="running", events=(event,), order=event,
                    details=dict(positions=0,orders=1,book_time=time.time(),latest=[7,"waiting"]))
        self.assertEqual(latest_signal(s), "")
        self.assertIn("กำลังรอราคา", last_order(s))

    def test_lost_mt5_does_not_keep_stale_counts(self):
        broker = Mock()
        broker.account.side_effect = ValueError("disconnected")
        details = dict(positions=2, orders=0, book_time=time.time())
        activity.update_book(Mock(), broker, None, details)
        self.assertIsNone(details["book_time"])
        self.assertIsNone(details["positions"])
        self.assertIsNone(details["orders"])

    def test_management_review_is_explicit_account_scoped_and_never_starts(self):
        from order_management import pending_review, acknowledge_review
        from bot_status import inspect_state
        state = Path(self.enterContext(tempfile.TemporaryDirectory())) / "receiver"
        state.mkdir()
        (state / "mt5-worker.stop").touch()
        journal = Journal(state / "alerts.sqlite3")
        with closing(journal.connect()) as db:
            db.execute("CREATE TABLE management(receipt,account_key,tag,action,status,note)")
            db.execute("INSERT INTO management VALUES(1,?,'tag','cancel','uncertain',?)",
                       (self.account,'{"ticket":123456789}'))
        self.enterContext(patch("bot_status.build_opener")).return_value.open.side_effect = OSError()
        self.enterContext(patch("bot_status.needs_setup",return_value=False))
        self.enterContext(patch("bot_status.read_target"))
        screen = self.enterContext(patch("bot_status.mt5_status",return_value=self.s.terminal))
        snapshot = inspect_state(state)
        self.assertEqual(control(snapshot,None)[0],"Review")
        review = snapshot.details["management_review"]
        self.assertIn("6789", review["label"])
        self.assertNotIn("12345", review["label"])
        screen.return_value = replace(self.s.terminal,identity="a"*64)
        with self.assertRaises(ValueError):
            acknowledge_review(state,self.account,review)
        screen.return_value = self.s.terminal
        with patch("MetaTrader5.order_send") as send, patch("panel_state.run_control") as start:
            acknowledge_review(state,self.account,review)
            send.assert_not_called()
            start.assert_not_called()
        self.assertIsNone(pending_review(journal.path,self.account))
        with closing(journal.connect()) as db:
            self.assertEqual(db.execute("SELECT status FROM management").fetchone()[0],"owner_reviewed")
        with self.assertRaises(ValueError):
            acknowledge_review(state,self.account,review)

    def test_switch_during_review_does_not_start_new_account(self):
        from desktop_panel import Panel
        p = object.__new__(Panel)
        p.s = replace(self.s, mode="review", stop_set=True)
        p.action = "Review"
        p.pressed = ("Review", self.account)
        p.block_until = p.generation = 0
        p.last_read = time.monotonic()
        p.tasks = {}
        p.root, p.pool, p.render = Mock(), Mock(), Mock()

        def switch(*args, **kwargs):
            p.s = replace(p.s, terminal=replace(p.s.terminal, identity="c"*64))
            return True

        with patch("desktop_panel.messagebox.askokcancel", side_effect=switch):
            p.click()
        p.pool.submit.assert_not_called()
        self.assertIn("เปลี่ยน", p.notice)

    def test_one_click_checks_before_start_and_never_blocks_stop(self):
        import desktop_panel as ui
        with patch.object(ui, "windows_prestart", return_value="รอราคา GOLD") as preflight, \
                patch.object(ui, "run_control", return_value="") as run:
            self.assertIn("GOLD",ui.checked_control("Start",self.s))
            run.assert_not_called()
            preflight.return_value = ""
            self.assertEqual(ui.checked_control("Start",self.s,manage=True),"")
            run.assert_called_once_with("Start",self.s,manage=True)
            ui.checked_control("Stop",self.s)
            run.assert_called_with("Stop",self.s,manage=False)
            self.assertEqual(preflight.call_count,2)

    def test_no_order_on_shortcut_launch_or_refresh(self):
        with patch("desktop_panel.run_control") as run, patch("desktop_panel.time.monotonic", return_value=1):
            from desktop_panel import Panel
            panel = object.__new__(Panel)
            panel.s, panel.clock, panel.tasks, panel.tunnel = replace(self.s, stop_set=True), self.clock, {}, None
            panel.stopping = panel.awaiting = False
            panel.block_until, panel.notice = 0, ""
            panel.title = panel.account = panel.hint = panel.sync = panel.button = Mock()
            panel.show_rows = Mock()
            with patch("desktop_panel.setup_issue",return_value="ยังขาด TEST"):
                panel.render()
                self.assertFalse(panel.action)
            with patch("desktop_panel.setup_issue",return_value=""):
                panel.render()
            self.assertEqual(panel.action, "Start")
            panel.pressed = ("Stop", self.account)
            panel.click()
            run.assert_not_called()

    def test_market_result_uses_actual_worker_decision_both_directions(self):
        from mt5_worker import process
        from entry_price import DEFAULT_MAX_ADVERSE_POINTS
        self.assertEqual(DEFAULT_MAX_ADVERSE_POINTS, 200)
        self.assertIn("200 จุด", panel_state.MARKET_RULE)
        for side in ("BUY", "SELL"):
            for points in (199, 200, 201):
                with self.subTest(side=side, points=points):
                    path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "db"
                    j = Journal(path)
                    j.desktop_update(self.s.session,time.time()-2,"running",{"account_key":self.account},"demo")
                    buy = side == "BUY"
                    signal = Signal("market@sample","GOLD",side,time.time(),"0.02",
                                    "2990" if buy else "3010","3010" if buy else "2990","3000")
                    self.assertEqual(j.accept(signal,"desktop"), "queued")
                    signal = j.next("demo")
                    broker, form = Mock(), Mock()
                    quote = Obj(ask=3000 + points/100, bid=3000 - points/100)
                    broker.validate.return_value = (quote,0.01)
                    broker.confirm.return_value = "order=12 deal=13 position=14 lots=0.02 price=3000"
                    dispatch = Mock()
                    def click(signal, before_dispatch):
                        before_dispatch()
                        dispatch()
                    form.click.side_effect = click
                    process(j,signal,"demo",broker,lambda:form,lambda:False,
                            max_adverse_points=DEFAULT_MAX_ADVERSE_POINTS,desktop_target=Obj(identity=self.account))
                    event, = activity.read_events(path,self.account,entry_only=True)
                    s = replace(self.s,mode="running",entry=event,events=(event,))
                    line = panel_state.latest_entry(s)
                    self.assertIn(f"{points}/200 จุด",line)
                    self.assertIn(side,line)
                    self.assertIn("Ask" if buy else "Bid",event.prices)
                    self.assertIn("Entry 3000",event.prices)
                    if points <= 200:
                        dispatch.assert_called_once()
                        self.assertIn("เข้าไม้แล้ว",line)
                    else:
                        dispatch.assert_not_called()
                        self.assertIn("ไม่เข้าไม้",line)
                        self.assertIn("เกิน 1 จุด",line)
                    self.assertIn(side,panel_state.latest_entry(replace(s,mode="stopped")))
                    self.assertNotIn(side,panel_state.latest_entry(replace(s,session="other")))

    def test_later_alerts_do_not_hide_skipped_market_reason(self):
        import bot_status
        state = Path(self.enterContext(tempfile.TemporaryDirectory()))
        j = Journal(state/"alerts.sqlite3")
        planb.initialize(j)
        j.desktop_update(self.s.session,time.time()-1,"running",{"account_key":self.account},"demo")
        signal = Signal("sample","GOLD","BUY",time.time(),"0.02","2990","3010","3000")
        j.accept(signal,"desktop")
        j.mark(signal.signal_id,"queued","skipped","insufficient or unknown margin PRIVATE")
        for _ in range(26):
            planb.record(j,{"stage":"CANCEL","side":"BUY"})
        with patch.object(bot_status,"needs_setup",return_value=False), \
                patch.object(bot_status,"read_target"), patch.object(bot_status,"mt5_status", return_value=self.s.terminal), \
                patch.object(bot_status,"build_opener") as http:
            http.return_value.open.side_effect = OSError
            s = bot_status.inspect_state(state)
        self.assertEqual(len(s.events),25)
        self.assertEqual(s.events[0].stage,"CANCEL")
        self.assertIn("เงินประกัน",panel_state.latest_entry(s))
        self.assertNotIn("PRIVATE",panel_state.latest_entry(s))
        self.assertFalse(activity.read_events(j.path, "x"*64,entry_only=True))

    def test_no_false_fill_for_pending_unknown_or_old_proof(self):
        pending = activity.Event(1,self.s.session,time.time(),"BUY STOP","",stage="PREP",status="placed")
        self.assertNotIn("เข้าไม้แล้ว",panel_state.entry_result(pending))
        self.assertIn("รอราคา",panel_state.entry_result(pending,"waiting"))
        self.assertIn("ปิดแล้ว",panel_state.entry_result(pending,"closed"))
        self.assertIn("หมดอายุ",panel_state.entry_result(pending,"expired"))
        uncertain = replace(pending,status="uncertain")
        self.assertIn("ห้ามส่งซ้ำ",panel_state.entry_result(uncertain))
        self.assertNotIn("ไม่เข้าไม้",panel_state.entry_result(uncertain))
        s = replace(self.s,mode="running",entry=pending,details=dict(
            book_time=time.time(),positions=1,orders=0,latest=[1,"open"]))
        self.assertIn("ยังเปิดอยู่",panel_state.latest_entry(s))
        self.assertNotIn("ยังเปิดอยู่",panel_state.latest_entry(replace(s,mode="stopped")))
        s.details["latest"] = [3,"open"]
        self.assertNotIn("ยังเปิดอยู่",panel_state.latest_entry(s))

    def test_capture_reason_and_system_failure_are_separate(self):
        j = Journal(Path(self.enterContext(tempfile.TemporaryDirectory()))/"db")
        j.desktop_update(self.s.session,time.time(),"running",{"account_key":self.account},"demo")
        signal = Signal("sample","GOLD","SELL",time.time()-1,"0.01","3010","2990","3000")
        self.assertEqual(j.accept(signal,"desktop"),"recorded")
        e, = activity.read_events(j.path,self.account)
        self.assertIn("ก่อนเริ่ม",panel_state.entry_result(e))
        s = replace(self.s,mode="running",health="demo")
        self.assertIn("Webhook",panel_state.system_issue(s,self.clock,"url-changed"))
        self.assertIn("ngrok",panel_state.system_issue(s,self.clock,"unavailable"))
        self.assertIn("เวลา",panel_state.system_issue(replace(s,mode="clock-paused"),None,None))
        self.assertEqual(panel_state.system_issue(s,self.clock,"ready"),"")
        s = replace(s,mode="review",details={"reason":"MT5 disconnected PRIVATE"})
        self.assertIn("ขาดการเชื่อมต่อ",panel_state.system_issue(s,self.clock,None))
        self.assertNotIn("PRIVATE",panel_state.system_issue(s,self.clock,None))

    def test_signals_orders_and_account_history_are_separate(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "db"
        journal = Journal(path)
        planb.initialize(journal)
        journal.desktop_update(self.s.session, time.time()-1, "running", {"account_key": self.account}, "demo")
        trade = Signal("demo-1", "GOLD", "SELL", time.time(), "0.02", "3002", "2998")
        journal.accept(trade, "desktop")
        journal.mark(trade.signal_id,"queued","filled","order=10 deal=11 position=12")
        journal.accept(replace(trade, signal_id="demo-2"), "desktop")
        journal.mark("demo-2","queued","skipped","entry price moved beyond limit: private")
        self.assertFalse(activity.read_events(path, "x"*64))
        events = activity.read_events(path, self.account)
        self.assertEqual(len(events), 2)
        event, = activity.read_events(path, self.account, orders_only=True)
        self.assertEqual(event.position, 12)
        s = replace(self.s, mode="running", events=events, order=event)
        self.assertIn("ราคาเกิน", latest_signal(s))
        self.assertNotIn("private", latest_signal(s))
        self.assertIn("SELL", last_order(s))
        self.assertIn("ยังไม่มี", latest_signal(replace(s, session="other")))
        planb.record(journal, {"stage":"PREP","side":"BUY","lots":"0.01"})
        with closing(journal.connect()) as db:
            db.execute("CREATE TABLE desktop_pending(receipt,account_key,status,note)")
            db.execute("INSERT INTO desktop_pending VALUES(1,?,'placed','55')", (self.account,))
        planb.record(journal, {"stage":"CANCEL","side":"BUY"})
        event, = activity.read_events(path, self.account, orders_only=True)
        self.assertEqual(event.ticket, 55)
        self.assertIn("BUY STOP", event.label)
        self.assertIn("เอง", activity.read_events(path, self.account)[0].result)
        journal.desktop_update(self.s.session, time.time(), "stopped", {"account_key": self.account})
        planb.record(journal, {"stage":"BREAKEVEN"})
        self.assertEqual(len(activity.read_events(path, self.account)), 4)

    def test_only_broker_proof_can_close_or_cancel(self):
        api = Mock(wraps=mt5)
        for name in dir(mt5):
            if name.startswith(("ORDER_STATE_", "DEAL_ENTRY_")):
                setattr(api, name, getattr(mt5, name))
        event = activity.Event(3, "session", time.time(), "BUY STOP", "placed", 55)
        order = Obj(ticket=55, symbol="GOLD", state=mt5.ORDER_STATE_CANCELED, position_id=89)
        api.history_orders_get.return_value = (order,)
        self.assertEqual(activity.reconcile(api, event, (), (order,)), "waiting")
        self.assertEqual(activity.reconcile(api, event, (), ()), "canceled")
        order.state = mt5.ORDER_STATE_EXPIRED
        self.assertEqual(activity.reconcile(api, event, (), ()), "expired")
        order.state = mt5.ORDER_STATE_FILLED
        self.assertEqual(activity.reconcile(api, event, (Obj(identifier=89,symbol="GOLD"),), ()), "open")
        api.history_deals_get.return_value = None
        self.assertEqual(activity.reconcile(api, event, (), ()), "unverified")
        api.history_deals_get.return_value = [Obj(position_id=89, symbol="GOLD", entry=e, volume=0.01)
                                             for e in (mt5.DEAL_ENTRY_IN, mt5.DEAL_ENTRY_OUT)]
        self.assertEqual(activity.reconcile(api, event, (), ()), "closed")

    def test_offline_shortcut_migration_preserves_unrelated_links(self):
        # Redirect both Desktop and the application directory before executing the installer.
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        desktop = base / "Desktop"
        desktop.mkdir()
        rt = base / "MT5ScreenTrader"
        exe = rt / "venv/Scripts/pythonw.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        (base / "bot_status.py").touch()
        template = Path(__file__).with_name("status-shortcut.ps1").read_text(encoding="utf-8-sig")
        token = "[Environment]::GetFolderPath('DesktopDirectory')"
        self.assertEqual(template.count(token), 1)
        script = base / "status-shortcut.ps1"
        script.write_text(template.replace(token, "(Join-Path $PSScriptRoot 'Desktop')"), encoding="utf-8-sig")
        test = base / "check.ps1"
        test.write_text(r"""
$ErrorActionPreference='Stop'
$desktop=Join-Path $PSScriptRoot 'Desktop'
$ws=New-Object -ComObject WScript.Shell
$old=$ws.CreateShortcut((Join-Path $desktop 'Bot Status.lnk'))
$old.TargetPath=Join-Path $PSScriptRoot 'MT5ScreenTrader\venv\Scripts\pythonw.exe'
$old.Arguments='-B "{0}"' -f (Join-Path $PSScriptRoot 'bot_status.py')
$old.WorkingDirectory=$PSScriptRoot
$old.Save()
$foreign=$ws.CreateShortcut((Join-Path $desktop 'Stop Bot.lnk'))
$foreign.TargetPath=Join-Path $env:SystemRoot 'notepad.exe'
$foreign.Save()
& (Join-Path $PSScriptRoot 'status-shortcut.ps1')
& (Join-Path $PSScriptRoot 'status-shortcut.ps1')
""", encoding="utf-8-sig")
        exe_ps = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
        result = subprocess.run([exe_ps,"-NoProfile","-NonInteractive","-File",test],
                                cwd=base, capture_output=True, env={**os.environ,"LOCALAPPDATA":str(base)},timeout=20)
        self.assertEqual(result.returncode,0,result.stderr.decode(errors="replace"))
        self.assertEqual({p.name for p in desktop.iterdir()}, {"Stop Bot.lnk","NONG ZUUS..lnk"})
        self.assertEqual(len(list((rt / "legacy-links").rglob("Bot Status.lnk"))),1)
