import contextlib, io, json, os, runpy, tempfile, unittest
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

SHA='b'*40

class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.c=runpy.run_path('hatcher-ci')['check'].__globals__
        self.p=runpy.run_path('hatcher-ci-status')['publish'].__globals__
        for g in [self.c,self.p]:
            for key in ('CONFIG','STATE','CACHE','OUTBOX'):
                g[key]=self.root/key
                g[key].mkdir(exist_ok=True)
            g['OWNER_FILE']=self.root/'owner'
        self.c['OWNER_FILE'].write_text('Example')
        self.config=self.c['CONFIG']/'docs.json'
        self.config.write_text(json.dumps({'branch':'main','test':'npm test'}))
        self.phases=[]
        def box(phase,script,args,**kw):
            self.phases.append(phase)
            if phase=='probe':
                return 'v24.11.0\n11.6.1\n3.11.9\n'
            if phase=='poll':
                self.assertEqual(args[0],'https://github.com/Example/docs.git')
                return SHA+'\trefs/heads/main\n'
            if phase=='fetch':
                self.assertEqual(args[-1],SHA)
                kw['output_file'].write(b'fixture')
            if phase=='test':
                self.assertEqual(args[0],SHA)
                return 'private test output'
        self.c['run_box']=box

    def test_non_root_can_read_top_level_and_subcommand_help(self):
        main=self.c['main']
        for argv in (['--help'], ['add', '--help']):
            with self.subTest(argv=argv):
                output=io.StringIO()
                with (
                    patch.object(self.c['os'], 'getuid', return_value=1000),
                    patch.object(self.c['sys'], 'argv', ['hatcher-ci', *argv]),
                    contextlib.redirect_stdout(output),
                ):
                    with self.assertRaises(SystemExit) as exc:
                        main()
                self.assertEqual(exc.exception.code, 0)
                self.assertIn('usage:', output.getvalue())
                if argv[0]=='add':
                    self.assertIn('usage: hatcher-ci add', output.getvalue())

    def test_non_root_operational_command_still_requires_sudo_before_state_access(self):
        for argv in (['status'], ['run', 'docs'], ['probe'], ['logs', 'docs']):
            with (
                self.subTest(argv=argv),
                patch.object(self.c['os'], 'getuid', return_value=1000),
                patch.object(self.c['sys'], 'argv', ['hatcher-ci', *argv]),
                patch.object(Path, 'glob', side_effect=AssertionError('config enumerated before root check')),
                patch.object(Path, 'read_text', side_effect=AssertionError('state/config read before root check')),
            ):
                with self.assertRaises(SystemExit) as exc:
                    self.c['main']()
                self.assertEqual(str(exc.exception), 'Run with sudo')
                self.assertEqual(self.phases, [])

    def test_dashboard_links_pr_and_keeps_branch_and_commit(self):
        record = dict(sha=SHA, result='PASS')
        self.c['record_run']('docs', record, 42)
        self.c['record_run']('docs', record)
        self.c['dashboard'](self.root, ['docs'])
        page = (self.root/'index.html').read_text()
        self.assertIn('<a href="https://github.com/Example/docs/pull/42">PR #42</a>', page)
        self.assertEqual(page.count('/pull/'), 1)
        self.assertIn('<td>Branch</td>', page)
        self.assertEqual(page.count('/Example/docs/commit/'+SHA), 2)

    def test_mixed_results_require_matching_source_project_and_full_sha(self):
        for project, pr, sha, status in [
            ('docs',42,SHA,'PASS'), ('docs',42,SHA,'FAIL'),
            ('docs',None,SHA,'PASS'), ('docs',43,SHA,'PASS'),
            ('docs',42,'b'*39+'a','PASS'), ('other',42,SHA,'PASS')]:
            self.c['record_run'](project, dict(sha=sha, result=status), pr)
        self.c['dashboard'](self.root, ['docs','other'])
        page = (self.root/'index.html').read_text()
        self.assertEqual(page.count('<mark>Mixed</mark>'), 2)
        self.assertEqual(page.count('data-mixed=""'), 4)

    def test_demo_offline_and_no_overwrite(self):
        dest = self.root/'example'
        self.c['OWNER_FILE'].unlink()
        with patch('os.getuid', return_value=1000), patch('sys.argv', ['hatcher-ci','demo','--output',str(dest)]):
            self.c['main']()
            page = (dest/'index.html').read_text()
            self.assertIn('Sample data', page)
            self.assertNotIn('https://github.com/', page)
            self.assertNotIn('src=', page)
            self.assertEqual(page.count('data-day='), 24)
            with self.assertRaisesRegex(SystemExit, 'new directory'):
                self.c['main']()
        self.assertFalse(list(self.c['STATE'].iterdir()))
        self.assertEqual(self.phases, [])

    def test_doctor_is_read_only_without_root(self):
        self.c['OWNER_FILE'].unlink()
        with patch('os.getuid',return_value=1000), patch('sys.argv',['hatcher-ci','doctor']), \
             patch('subprocess.run',side_effect=AssertionError), patch.object(Path,'is_socket',return_value=False), \
             contextlib.redirect_stdout(io.StringIO()) as output, self.assertRaises(SystemExit) as exc:
            self.c['main']()
        self.assertEqual(exc.exception.code, 1)
        self.assertIn('MISSING Docker socket',output.getvalue())
        self.assertFalse(list(self.c['STATE'].iterdir()))

    def test_doctor_reports_missing_cli_even_with_socket(self):
        missing = self.root/'missing-docker'
        self.c['DOCKER'] = str(missing)
        self.c['OWNER_FILE'].unlink()
        with (
            patch('os.getuid', return_value=1000),
            patch('sys.argv', ['hatcher-ci', 'doctor']),
            patch('subprocess.run', side_effect=AssertionError) as run,
            patch.object(Path, 'is_socket', return_value=True),
            contextlib.redirect_stdout(io.StringIO()) as output,
            self.assertRaises(SystemExit) as exc,
        ):
            self.c['main']()
        self.assertEqual(exc.exception.code, 1)
        self.assertIn('MISSING Docker CLI', output.getvalue().splitlines())
        self.assertIn('OK Docker socket', output.getvalue().splitlines())
        run.assert_not_called()
        self.assertFalse(list(self.c['STATE'].iterdir()))
        self.assertEqual(self.phases, [])

    def test_exact_commit_skips_then_rechecks(self):
        check=self.c['check']
        self.assertTrue(check('docs',False))
        self.assertTrue(check('docs',False))
        self.assertEqual(self.phases,['poll','fetch','probe','test','poll'])
        self.config.write_text(json.dumps({'branch':'main','test':'node --test'}))
        self.assertTrue(check('docs',False))
        self.assertTrue(check('docs',True))
        self.assertEqual(self.phases.count('test'),3)
        data=json.loads(next(self.p['OUTBOX'].glob('*.json')).read_text())
        self.assertEqual(data,{'project':'docs','sha':SHA,'state':'success'})

    def test_failed_checks_are_retried(self):
        box=self.c['run_box']
        def fail(phase,*a,**kw):
            if phase=='test':
                raise RuntimeError('test exit 2')
            return box(phase,*a,**kw)
        self.c['run_box']=fail
        self.assertFalse(self.c['check']('docs',False))
        self.assertEqual(json.loads(next(self.p['OUTBOX'].glob('*')).read_text())['state'],'failure')
        self.c['run_box']=box
        self.assertTrue(self.c['check']('docs',False))

    def test_test_phase_duration_history_and_dashboard(self):
        clock=[100.0]
        self.c['monotonic']=lambda: clock[0]
        original=self.c['run_box']
        elapsed=[2.75,0.0,1.0]
        def box(phase,*args,**kw):
            if phase=='poll':
                clock[0]+=11
            elif phase=='fetch':
                clock[0]+=23
                if not elapsed:
                    raise RuntimeError('fetch exit 2')
            elif phase=='test':
                clock[0]+=elapsed.pop(0)
                if not elapsed:
                    raise RuntimeError('test exit 2')
            return original(phase,*args,**kw)
        self.c['run_box']=box
        check=self.c['check']
        self.assertTrue(check('docs',False))
        self.assertTrue(check('docs',False)) # skip is not another completed run
        self.assertTrue(check('docs',True))
        self.assertFalse(check('docs',True)) # failed test still measured
        self.assertFalse(check('docs',True)) # failed fetch has no duration
        history=self.c['STATE']/'runs'/'history.json'
        runs=self.c['read'](history)['runs']
        self.assertEqual(len(runs),4)
        self.assertNotIn('duration_seconds',runs[0])
        self.assertEqual([r['duration_seconds'] for r in runs[1:]], [1.0,0.0,2.75])
        self.assertEqual([r['result'] for r in runs],['FAIL','FAIL','PASS','PASS'])
        runs.append(dict(project='docs',sha=SHA,result='PASS',time='2026-01-01T00:00:00',pr=None))
        self.c['save'](history,{'runs':runs})
        site=self.root/'web'
        self.c['dashboard'](site,['docs'])
        page=(site/'index.html').read_text()
        self.assertIn('<th>Duration</th>',page)
        self.assertIn('<td>2.75 s</td>',page)
        self.assertIn('<td>0.00 s</td>',page)
        self.assertIn('<td class="FAIL">FAIL</td><td>1.00 s</td>',page)
        self.assertIn('<td class="FAIL">FAIL</td><td>—</td>',page)
        self.assertIn('<td class="PASS">PASS</td><td>—</td>',page)
        data=json.loads(next(self.p['OUTBOX'].glob('*.json')).read_text())
        self.assertEqual(set(data),{'project','sha','state'})

    def test_pull_test_phase_duration(self):
        self.c['monotonic']=iter([50.0,53.5]).__next__
        self.c['list_pulls']=lambda *args:[[4,SHA,"outside/docs"]]
        cfg={'branch':'main','test':'npm test','pull_requests':'all'}
        self.config.write_text(json.dumps(cfg))
        original=self.c['run_box']
        def box(phase,script,args,**kw):
            if phase=='poll':
                return SHA+"\trefs/pull/4/head\n"
            return original(phase,script,args,**kw)
        self.c['run_box']=box
        self.assertTrue(self.c['check_pulls']('docs',cfg,True))
        runs=self.c['read'](self.c['STATE']/'runs'/'history.json')['runs']
        self.assertEqual(len(runs),1)
        self.assertEqual(runs[0]['pr'],4)
        self.assertEqual(runs[0]['duration_seconds'],3.5)

    def test_invalid_repo_branch_and_owner(self):
        for name in ['../repo','org/repo','--help','repo ','']:
            with self.assertRaises(ValueError):
                self.c['check_name'](name)
        with self.assertRaises(ValueError):
            self.c['validate']({'branch':'a..b','test':'ls'})
        self.c['OWNER_FILE'].write_text('a/b')
        self.assertFalse(self.c['check']('docs',False))
        self.assertEqual(self.phases,[])

    def test_container_limits(self):
        for option in ['--cap-drop=ALL','--read-only','--pids-limit=96','--user=65534:65534','--cpus=1']:
            self.assertIn(option,self.c['FLAGS'])

    def test_offline_publisher_retry_and_deduplication(self):
        sent=[]
        def api(*args):
            if args[0]=='--method':
                self.assertIn('repos/Example/docs/statuses/'+SHA,args)
                sent.append(dict(a.split('=',1) for a in args if '=' in a))
                if len(sent)==1:
                    raise RuntimeError('connection closed after POST')
                return sent[-1]
            return {'sha':SHA,'statuses':sent[-1:]}
        self.p['gh']=api
        # The emitted file belongs to this test's temporary, unprivileged user.
        original=Path.stat
        def stat(p,*a,**kw):
            s=original(p,*a,**kw)
            return os.stat_result((*s[:4],0,*s[5:])) if p.parent==self.p['OUTBOX'] else s
        with patch.object(Path,'stat',stat):
            self.c['emit']('docs',SHA,'pending')
            self.assertEqual(self.p['main'](),1)
            self.assertEqual(self.p['main'](),0)
            self.c['emit']('docs',SHA,'success')
            self.assertEqual(self.p['main'](),0)
            self.assertEqual(self.p['main'](),0)
        self.assertEqual([s['state'] for s in sent],['pending','success'])
        self.assertTrue(all(set(s)=={'context','description','state'} for s in sent))

    def test_badge_accessible_name_and_visible_result_match_each_state(self):
        for state in ("PASS", "FAIL", "PENDING"):
            with self.subTest(state=state):
                svg=ET.fromstring(self.c["badge"](state))
                self.assertEqual(svg.tag,"{http://www.w3.org/2000/svg}svg")
                self.assertEqual(svg.get("role"),"img")
                self.assertEqual(svg.get("aria-label"),f"Hatcher CI {state}")
                labels=[node.text for node in svg.findall(".//{http://www.w3.org/2000/svg}text")]
                self.assertIn(state,labels)

    def test_dashboard_and_retention(self):
        self.c["check"]("docs",False)
        site=self.root/"web"
        self.c["dashboard"](site,["docs"])
        self.assertIn("PASS",(site/"docs.svg").read_text())
        page=(site/"index.html").read_text()
        self.assertIn(SHA,page)
        self.assertNotIn("private test output",page)
        file=next(self.c["OUTBOX"].glob("*.json"))
        os.utime(file,(1,1))
        cache=self.p["CACHE"]
        self.c["prune"](cache)
        self.assertTrue(file.exists())
        (cache/file.name).write_text("unconfirmed")
        self.c["prune"](cache)
        self.assertTrue(file.exists())
        (cache/file.name).write_text("success")
        self.c["prune"](cache)
        self.assertFalse(file.exists())

    def test_dashboard_empty_filtered_history(self):
        site=self.root/"web"
        self.c["dashboard"](site,["docs"])
        self.assertIn("No completed runs yet.",(site/"index.html").read_text())
        history=self.c["STATE"]/"runs"/"history.json"
        history.parent.mkdir(exist_ok=True)
        runs=[dict(project="other",sha=SHA,result="PASS",time="2026-01-01T00:00:00+00:00",pr=None)]
        self.c["save"](history,{"runs":runs})
        self.c["dashboard"](site,["docs"])
        page=(site/"index.html").read_text()
        self.assertIn("No completed runs yet.",page)
        self.assertNotIn("other",page)
        runs.append(dict(project="docs",sha=SHA,result="PASS",time="2026-01-01T00:00:00+00:00",pr=None))
        self.c["save"](history,{"runs":runs})
        self.c["dashboard"](site,["docs"])
        self.assertNotIn("No completed runs yet.",(site/"index.html").read_text())

    def test_dashboard_time_elements_preserve_utc_instants_and_display(self):
        current="2026-12-30T12:34:56+00:00"
        self.c["now"]=lambda:current
        timestamps=[current,"2026-01-01T00:00:00","2026-12-30T14:34:56+02:00","<unknown>","2026-01-01"]
        runs=[dict(project="docs",sha=SHA,result="PASS",time=t,pr=None) for t in timestamps]
        history=self.c["STATE"]/"runs"/"history.json"
        history.parent.mkdir()
        self.c["save"](history,{"runs":runs})
        site=self.root/"web"
        self.c["dashboard"](site,["docs"])
        page=(site/"index.html").read_text()
        class TimeElements(HTMLParser):
            def __init__(self):
                super().__init__()
                self.values=[]
                self.current=None
            def handle_starttag(self,tag,attrs):
                if tag=="time":
                    self.current=[dict(attrs).get("datetime"),""]
            def handle_data(self,data):
                if self.current is not None:
                    self.current[1]+=data
            def handle_endtag(self,tag):
                if tag=="time":
                    self.values.append(self.current)
                    self.current=None
        parser=TimeElements()
        parser.feed(page)
        expected=[current,current,"2026-01-01T00:00:00+00:00",current]
        self.assertEqual([v[0] for v in parser.values],expected)
        self.assertEqual([v[1] for v in parser.values],
                         ["2026-12-30 12:34:56","2026-12-30 12:34:56",
                          "2026-01-01 00:00:00","2026-12-30 12:34:56"])
        self.assertIn(' UTC</header>',page)
        self.assertIn('<td>&lt;unknown&gt;</td>',page)
        self.assertIn('<td>2026-01-01</td>',page)
        self.assertIn('<th>Finished (UTC)</th><th>Project</th><th>Source</th>',page)

    def test_dashboard_fractional_times_use_only_exact_html_precision(self):
        timestamps=["2026-01-01T02:00:00.123+02:00","2026-01-01T02:00:01.123456+02:00"]
        runs=[dict(project="docs",sha=SHA,result="PASS",time=t,pr=None) for t in timestamps]
        history=self.c["STATE"]/"runs"/"history.json"
        history.parent.mkdir()
        self.c["save"](history,{"runs":runs})
        site=self.root/"web"
        self.c["dashboard"](site,["docs"])
        page=(site/"index.html").read_text()
        self.assertIn('<td><time datetime="2026-01-01T00:00:00.123+00:00">2026-01-01 00:00:00</time></td>',page)
        self.assertIn('<td>2026-01-01 00:00:01</td>',page)

    def test_dashboard_keeps_history_when_utc_conversion_overflows(self):
        current="2026-12-30T12:34:56+00:00"
        self.c["now"]=lambda:current
        timestamps=["0001-01-01T00:00:00+01:00","0001-01-01T00:00:00+00:00",
                    current,"9999-12-31T23:59:59-01:00"]
        history=self.c["STATE"]/"runs"/"history.json"
        history.parent.mkdir()
        runs=[dict(project="docs",sha=SHA,result="PASS",time=t,pr=None) for t in timestamps]
        self.c["save"](history,{"runs":runs})
        site=self.root/"web"
        self.c["dashboard"](site,["docs"])
        page=(site/"index.html").read_text()
        self.assertIn('<td>0001-01-01 00:00:00</td>',page)
        self.assertIn('<td>9999-12-31 23:59:59</td>',page)
        self.assertIn('<td><time datetime="0001-01-01T00:00:00+00:00">0001-01-01 00:00:00</time></td>',page)
        self.assertIn(f'<td><time datetime="{current}">2026-12-30 12:34:56</time></td>',page)
        self.assertEqual(page.count('<td class="PASS">PASS</td>'),4)
        self.assertEqual(page.count('<time datetime='),3)

    def test_dashboard_card_without_receipt_is_pending_without_commit_link(self):
        self.c["check"]("docs",False)
        site=self.root/"web"
        self.c["dashboard"](site,["docs","new-docs"])
        page=(site/"index.html").read_text()
        card=page.split('<h2>new-docs</h2>',1)[1].split('</section>',1)[0]
        self.assertIn('<img src="new-docs.svg" alt="PENDING">',card)
        self.assertNotIn('<a ',card)
        badge=ET.parse(site/"new-docs.svg").getroot()
        self.assertEqual(badge.get("aria-label"),"Hatcher CI PENDING")
        self.assertFalse((self.c["STATE"]/"new-docs.json").exists())

    def test_pr_gate_exact_sha_and_isolation(self):
        cfg={"branch":"main","test":"npm test","pull_requests":"reviewed"}
        self.config.write_text(json.dumps(cfg))
        self.c["list_pulls"]=lambda *args:[[4,SHA,"outside/docs"]]
        check=self.c["check_pulls"]
        self.assertTrue(check("docs",cfg,True))
        self.assertFalse(self.phases)
        (self.c["CONFIG"]/"docs-pr-4.approved").write_text(SHA)
        original=self.c["run_box"]
        def box(phase,script,args,**kw):
            if phase=="poll":
                return SHA+"\trefs/pull/4/head\n"
            return original(phase,script,args,**kw)
        self.c["run_box"]=box
        self.assertTrue(check("docs",cfg,True))
        self.assertEqual(self.phases,["fetch","probe","test"])
        self.assertFalse((self.c["STATE"]/"docs.json").exists())
        self.c["run_box"]=lambda *a,**kw:"a"*40+"\trefs/pull/4/head\n"
        self.assertFalse(check("docs",cfg,True))
        self.assertEqual(self.phases,["fetch","probe","test"])

    def test_yaml_subset(self):
        load=self.c["load_config"]
        self.assertEqual(load(Path(".hatcher-ci.yml"))["pull_requests"],"reviewed")
        self.config.write_text("branch: main\ntest: exit 0\ntest: ignored\n")
        with self.assertRaises(ValueError):
            load(self.config)

    def test_quoted_yaml_command_preserves_colon_and_hash_like_json(self):
        command="echo build: #42"
        self.config.write_text('\n  # operator comment\n\nbranch: main\ntest: "echo build: #42"\n\n')
        load=self.c["load_config"]
        yaml_config=load(self.config)
        json_path=self.root/"equivalent.json"
        json_path.write_text(json.dumps({"branch":"main","test":command}))
        self.assertEqual(yaml_config["test"],command)
        self.assertEqual(yaml_config,load(json_path))

    def test_alert_is_opt_in_and_deduplicated(self):
        notify=runpy.run_path("hatcher-ci-notify")["notify"]
        notify.__globals__["CACHE"]=self.p["CACHE"]
        path=self.root/"docs.json"
        path.write_text(json.dumps(dict(project="docs",sha=SHA,state="failure",output="sensitive")))
        messages=[]
        notify(path,messages.append)
        notify(path,messages.append)
        self.assertEqual(len(messages),1)
        self.assertNotIn("sensitive",messages[0])

    def test_fingerprints_and_evidence_are_scoped_and_private(self):
        check=self.c['check']
        state=self.c['STATE']
        runs=lambda: self.c['read'](state/'runs/history.json')['runs']
        self.assertTrue(check('docs',False))
        first=runs()[0]
        self.assertEqual(first['inputs']['node'],'v24.11.0')
        self.assertEqual(first['inputs']['npm'],'11.6.1')
        self.assertEqual(first['inputs']['python'],'3.11.9')
        self.assertEqual(first['inputs']['image'],self.c['IMAGE'].split(':')[-1])
        self.assertTrue(check('docs',True))
        self.assertEqual(first['fingerprint'],runs()[0]['fingerprint'])
        diff=self.root/'review.patch'
        tree=self.root/'tree.json'
        diff.write_bytes(b'PRIVATE_PATCH')
        tree.write_bytes(b'PRIVATE_DEPENDENCY')
        with patch('os.getuid',return_value=0),patch('os.umask'),patch('sys.argv',
                ['hatcher-ci','attest','docs','--sha',SHA,'--reviewer','PrivateUser',
                 '--diff',str(diff),'--tree',str(tree),'--config-commit','d'*40]):
            self.c['main']()
        self.assertTrue(check('docs',False))
        self.assertEqual(len(runs()),3)
        current=runs()[0]
        self.assertNotEqual(first['fingerprint'],current['fingerprint'])
        self.assertEqual(current['review']['reviewer'],'PrivateUser')
        self.assertEqual(current['inputs']['tree'],self.c['digest'](tree.read_bytes()))
        self.assertEqual(current['inputs']['diff'],self.c['digest'](diff.read_bytes()))
        self.assertEqual(current['inputs']['config_commit'],'d'*40)
        self.assertTrue(check('docs',False))
        self.assertEqual(len(runs()),3)
        cfg=self.c['read'](self.config)
        for config,sha,pr in [(cfg,SHA,1),(cfg,'c'*40,None),({**cfg,'test':'new'},SHA,None)]:
            inputs,note=self.c['inputs_for']('docs',config,sha,pr)
            self.assertFalse(note)
            self.assertNotIn('tree',inputs)
        self.c['dashboard'](self.root,['docs'])
        page=(self.root/'index.html').read_text()
        self.assertIn('Compare attempts',page)
        self.assertIn(current['inputs']['diff'],page)
        for text in ['PrivateUser','PRIVATE_PATCH','PRIVATE_DEPENDENCY','npm test','reviewed_at']:
            self.assertNotIn(text,page)

    def test_attestation_never_grants_fork_permission(self):
        cfg={'branch':'main','test':'npm test','pull_requests':'reviewed'}
        self.config.write_text(json.dumps(cfg))
        self.c['list_pulls']=lambda *args:[[4,SHA,'outside/docs']]
        attest=self.c['attest']
        attest('docs',SHA,4,'alice',self.config,None)
        self.assertTrue(self.c['check_pulls']('docs',cfg,True))
        self.assertFalse(self.phases)
        for sha,pr in [('bad',4),(SHA,0),(SHA,-1)]:
            with self.assertRaises(SystemExit):
                attest('docs',sha,pr,'alice',self.config,None)

    def test_probe_failure_and_invalid_fields(self):
        with patch.dict(self.c,run_box=lambda *a,**k:'v24.0.0\nPRIVATE\n3.11.0'):
            self.assertEqual(self.c['tool_versions']('docs'),{'node':'v24.0.0','python':'3.11.0'})
        with patch.dict(self.c,run_box=unittest.mock.Mock(side_effect=RuntimeError('offline'))):
            self.assertEqual(self.c['tool_versions']('docs'),{})
        self.assertEqual(self.c['public_inputs']({'inputs':{'node':'<script>','config':'secret','private':'x'}}),{})

    def test_compare_scopes_to_project_source_and_full_commit(self):
        history=self.c['STATE']/'runs/history.json'
        history.parent.mkdir()
        run=dict(project='docs',sha=SHA,pr=None,result='FAIL',source_id='one',
                 time='2027-01-01T00:00:00Z',inputs={'node':'v24.0.0'})
        rows=[run,dict(run,pr=5),dict(run,source_id='two'),dict(run,sha=SHA[:-1]+'1'),
              dict(run,project='separate'),dict(run,project='separate')]
        def render():
            self.c['save'](history,{'runs':rows})
            self.c['dashboard'](self.root,['docs'])
            return (self.root/'index.html').read_text()
        self.assertNotIn('id="compare"',render())
        rows.append(dict(run,result='PASS',inputs={}))
        page=render()
        self.assertIn('id="compare"',page)
        self.assertNotIn('separate',page)
        self.assertEqual(page.count('<mark>Mixed</mark>'),2)

    def test_demo_preserves_existing_output_directory_with_user_files(self):
        dest = self.root/'existing'
        dest.mkdir()
        (dest/'index.html').write_bytes(b'<html>user-authored</html>')
        (dest/'notes.txt').write_bytes(b'keep me\n')
        before = {p.name: p.read_bytes() for p in dest.iterdir()}
        self.c['OWNER_FILE'].unlink()
        with patch('os.getuid', return_value=1000), patch('sys.argv', ['hatcher-ci','demo','--output',str(dest)]), \
             contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as exc:
            self.c['main']()
        self.assertIn('new directory', str(exc.exception))
        after = {p.name: p.read_bytes() for p in dest.iterdir()}
        self.assertEqual(after, before)
        self.assertFalse(list(self.c['STATE'].iterdir()))
        self.assertEqual(self.phases, [])

if __name__=="__main__":
    unittest.main()
