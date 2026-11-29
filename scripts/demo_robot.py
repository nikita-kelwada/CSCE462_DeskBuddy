"""Run the integrated software acceptance demo with mock outputs and a JSON report."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deskbuddy.config import Config
from deskbuddy.web_app import Dashboard


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report', default='data/validation/robot-demo.json')
    args=parser.parse_args()
    report={'generated_at':datetime.now(timezone.utc).isoformat(), 'mode':'simulation',
            'hardware_verified':False, 'checks':[], 'trace':[]}
    d=None
    started=time.monotonic()
    def snapshot():
        s=d.snapshot()
        report['trace'].append({'elapsed':round(time.monotonic()-started,3), 'state':s['state'],
            'left':s['robot']['left'],'right':s['robot']['right'],'inhibited':s['robot']['inhibited'],
            'safety':s['robot']['reason'],'attention':s['attention']['status'],'facing':s['autonomy']['active']})
        return s
    def wait(predicate, description, timeout=3):
        until=time.monotonic()+timeout
        while time.monotonic()<until:
            s=snapshot()
            if predicate(s):return s
            time.sleep(.02)
        raise AssertionError(f'Timed out: {description}')
    def passed(name):
        report['checks'].append({'name':name,'status':'passed'})
        print('PASS', name, flush=True)
    def reset():
        time.sleep(.10)
        d.command('/api/robot', {'action':'reset'})
    try:
        with tempfile.TemporaryDirectory(prefix='robot-demo-') as temp:
            d=Dashboard(Config(focus_seconds=2,break_seconds=1,greeting_seconds=.1,celebration_seconds=.1,
                               safe_settle=.04,attention_grace_seconds=.25,attention_nudge_seconds=.6,
                               autonomy_enabled=True,auto_turn_seconds=.3,auto_turn_cooldown=.1), Path(temp)/'demo.sqlite3')
            d.start()
            assert snapshot()['robot']['inhibited']
            reset()
            passed('Startup inhibits wheels until explicit healthy reset')
            d.app.camera.set(detected=True,face_visible=True,x=.7)
            d.command('/api/autonomy',{'action':'face'})
            wait(lambda s:s['robot']['left']>0 and s['robot']['right']<0,'autonomous turn')
            d.app.camera.set(x=0)
            wait(lambda s:s['robot']['left']==s['robot']['right']==0,'centered stop')
            passed('Camera-guided facing commands rotation and parks at center (injected target)')
            d.command('/api/drive',{'client':'demo','sequence':1,'epoch':d.drive_epoch,'direction':'up','speed':.15})
            wait(lambda s:s['robot']['left']>0,'manual forward')
            wait(lambda s:not s['robot']['manual_active'] and s['robot']['left']==0,'expired drive lease')
            passed('App drive lease expires without renewal and stops wheels')
            for signal, name in [('obstacle','IR obstacle'),('edge','cliff')]:
                d.command('/api/robot',{'action':signal})
                wait(lambda s:s['robot']['inhibited'],'sensor latch')
                try:
                    d.command('/api/robot',{'action':'reset'})
                except ValueError:
                    pass
                else:
                    raise AssertionError('Reset accepted during active fault')
                d.command('/api/robot',{'action':signal})
                assert snapshot()['robot']['inhibited']
                reset()
                passed(f'{name} stops/latches; clearing alone does not resume')
            d.command('/api/timer',{'action':'reset'})
            previous_event = d.app.event_id
            d.command('/api/robot',{'action':'physical_tap'})
            wait(lambda s:any(e['id']>previous_event and e['kind']=='reaction' for e in s['events']),
                 'physical tap reaction')
            passed('Mock physical tap reaches the companion through the sensor path')
            d.command('/api/timer',{'action':'start'})
            wait(lambda s:s['state']=='focus','focus starts through app')
            d.app.camera.set(face_visible=False,x=.7)
            wait(lambda s:s['attention']['nudges']>=1 and s['autonomy']['active'],'attention cue')
            wait(lambda s:abs(s['robot']['left'])>0,'physical check-in turn')
            passed('Sustained face absence triggers a bounded physical check-in')
            d.app.camera.set(failed=True)
            wait(lambda s:s['robot']['inhibited'] and s['attention']['status']=='unknown','camera failure')
            d.app.camera.set(failed=False,face_visible=True,x=0)
            reset()
            passed('Camera failure becomes unknown and inhibits wheels')
            wait(lambda s:len(s['sessions'])==1 and s['state']=='break','recorded focus completion')
            wait(lambda s:s['state']=='idle','break/celebration completion')
            assert len(snapshot()['sessions'])==1
            passed('Focus → recorded session → celebration → break → idle, counted once')
            d.command('/api/timer',{'action':'start'})
            d.command('/api/timer',{'action':'pause'})
            d.close();d=None
            restored=Dashboard(Config(),Path(temp)/'demo.sqlite3')
            try:
                s=restored.snapshot()
                assert s['state']=='focus' and s['paused'] and s['robot']['inhibited']
            finally:
                restored.close()
            passed('Restart recovers the unfinished session paused with motors inhibited')
        report['status']='passed'
    except Exception as exc:
        report['status']='failed';report['error']=str(exc)
        print('FAIL',str(exc),file=sys.stderr)
    finally:
        if d:
            d.close()
        target=Path(args.report);target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(report,indent=2)+'\n')
        print('Report:',target.resolve())
    return 0 if report['status']=='passed' else 1


if __name__=='__main__':
    raise SystemExit(main())
