"""Native HA watchdog regressions. Run in an isolated container, --network none.

Real package scripts, timers and event scheduler; only allowlisted virtual valves.
Template instrumentation counts actual safety evaluations, not last_triggered.
"""
import asyncio
from datetime import datetime, timezone
import hashlib
import json
import logging
import subprocess
import sys
from pathlib import Path
import tempfile
import time
from unittest.mock import patch

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import State
from homeassistant.helpers.template import Template
from runtime_fixture import ROOT, create_hass
from network_fixture import sandbox_network

RESULTS = []
EVALUATIONS = []
ORIGINAL_RENDER = Template.async_render


def counted_render(self, *args, **kwargs):
    if self.template.startswith("{% set output = states('input_text.irrigation_active_switch')"):
        EVALUATIONS.append(time.monotonic())
    return ORIGINAL_RENDER(self, *args, **kwargs)


def check(name, truth, detail=None):
    row = {'id': name, 'passed': bool(truth), 'detail': detail}
    RESULTS.append(row)
    print(json.dumps(row), flush=True)
    assert truth, row


async def until(predicate, timeout=12):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(.01)


async def campaign():
    faults = {}
    h, calls = await create_hass(Path(tempfile.mkdtemp(prefix='watchdog-')), faults=faults)
    timeline=[]
    def observe(event):
        e=event.data['entity_id']
        if e in ['input_boolean.irrigation_cycle3_running','input_text.irrigation_active_switch','input_text.irrigation_active_cycle','input_boolean.irrigation_stop_in_progress','script.irrigation_run_a_cycle','script.irrigation_cancel_irrigation','automation.irrigation_triggered_cycle_start']:
            s=event.data.get('new_state')
            timeline.append([time.monotonic(),e,s.state if s else None,dict(s.attributes).get('current') if s else None])
    h.bus.async_listen('state_changed',observe)
    def state(e):
        s = h.states.get(e)
        return s.state if s else None
    async def svc(d, a, **data):
        await h.services.async_call(d, a, data, blocking=True)
    async def boolean(n, on):
        await svc('input_boolean', 'turn_on' if on else 'turn_off', entity_id='input_boolean.irrigation_'+n)
    async def text(n, value):
        await svc('input_text', 'set_value', entity_id='input_text.irrigation_'+n, value=value)
    async def number(n, value):
        await svc('input_number', 'set_value', entity_id='input_number.irrigation_'+n, value=value)
    def quiet():
        return (h.states.get('automation.irrigation_output_watchdog').attributes['current'] == 0
                and state('script.irrigation_cancel_irrigation') == 'off'
                and state('input_boolean.irrigation_stop_in_progress') == 'off')
    async def idle_check(name):
        # A service return can precede its state_changed listeners. Exclude the
        # requested transition itself before measuring steady-state idle.
        await asyncio.sleep(.2)
        await until(quiet)
        before = len(EVALUATIONS)
        await asyncio.sleep(5.3)
        check(name, len(EVALUATIONS) == before and quiet(), {'evaluations': len(EVALUATIONS)-before})
    async def active():
        await boolean('cycle3_running', True)
        try:
            await until(lambda: state('switch.kloggy_fixture_zone1') == 'on')
        except TimeoutError:
            print('START TIMEOUT '+json.dumps({'timeline':timeline[-40:],'calls':calls[-20:]}),flush=True)
            raise
    async def clean():
        await svc('script', 'irrigation_cancel_irrigation')
        await until(quiet)
    try:
        # A non-allowlisted output must fail at the fixture service boundary.
        try:
            await svc('switch', 'turn_on', entity_id='switch.not_a_fixture')
        except Exception as exc:
            check('containment.reject_unknown_valve', 'Containment' in str(exc))
        else:
            check('containment.reject_unknown_valve', False)
        await idle_check('idle.master_off.no_periodic_evaluation')
        await boolean('master_control_switch', True)
        await idle_check('idle.master_on.no_periodic_evaluation')
        await boolean('testing_mode', True)
        await number('number_of_zones', 1)
        await text('zone1_switch_entity_id', 'switch.kloggy_fixture_zone1')
        for n in range(1,17):
            await number(f'cycle3_zone{n}_duration', 60 if n == 1 else 0)
        await boolean('disable_switches', False)
        await asyncio.sleep(.2)
        await active()
        check('start.no_false_cancellation', state('script.irrigation_run_a_cycle') == 'on')
        await asyncio.sleep(.2)
        before = len(EVALUATIONS)
        await asyncio.sleep(5.3)
        check('active.periodic_evaluation', len(EVALUATIONS) > before and state('switch.kloggy_fixture_zone1') == 'on')
        # Time expires without a helper event: five-second supervision must catch it.
        await svc('input_datetime', 'set_datetime', entity_id='input_datetime.irrigation_failsafe_deadline', timestamp=time.time()+2)
        began=time.monotonic()
        await until(lambda: state('switch.kloggy_fixture_zone1') == 'off', 7)
        check('deadline.time_passage', 1 < time.monotonic()-began < 7)
        await until(quiet)
        await active()
        began=time.monotonic()
        await svc('script','turn_off',entity_id='script.irrigation_run_a_cycle')
        await until(lambda: state('switch.kloggy_fixture_zone1') == 'off', 2)
        check('worker.failure.event_response', time.monotonic()-began < 2)
        await until(quiet)
        await active()
        began=time.monotonic()
        await svc('input_datetime','set_datetime',entity_id='input_datetime.irrigation_failsafe_deadline',timestamp=time.time()-1)
        await until(lambda: state('switch.kloggy_fixture_zone1') == 'off',2)
        check('deadline.changed.event_response', time.monotonic()-began < 2)
        await until(quiet)
        # Manual setup writes backup before its worker starts. It must not be killed.
        saved = [state(f'input_number.irrigation_cycle3_zone{n}_duration') for n in range(1,17)]
        await svc('script','turn_on',entity_id='script.irrigation_run_a_single_zone_on_demand',variables={'zone':'zone1'})
        await until(lambda: state('switch.kloggy_fixture_zone1') == 'on')
        check('manual.start.handoff', state('input_text.irrigation_single_zone_backup').startswith('{'))
        await svc('script','turn_off',entity_id='script.irrigation_run_a_single_zone_on_demand')
        await asyncio.sleep(.2)
        check('manual.failure.preserves_worker_semantics', state('switch.kloggy_fixture_zone1') == 'on')
        await svc('script','turn_off',entity_id='script.irrigation_run_a_cycle')
        await until(quiet)
        check('manual.failure.restores_backup', state('input_text.irrigation_single_zone_backup') == '' and saved == [state(f'input_number.irrigation_cycle3_zone{n}_duration') for n in range(1,17)])
        # Disable the starter to create truly orphaned running flags.
        await svc('automation','turn_off',entity_id='automation.irrigation_triggered_cycle_start')
        await boolean('cycle3_running',True)
        await until(lambda: state('input_boolean.irrigation_cycle3_running') == 'off',2)
        check('residual.running_flag', True)
        await until(quiet)
        await text('active_cycle','cycle2')
        await until(lambda: state('input_text.irrigation_active_cycle') == '',2)
        check('residual.cycle', True)
        await until(quiet)
        await text('single_zone_backup',json.dumps({'d':[0]*16, 's':[False,False]}))
        await until(lambda: state('input_text.irrigation_single_zone_backup') == '',2)
        check('residual.backup', True)
        await until(quiet)
        # Re-enable must inspect an existing snapshot without another helper event.
        await svc('automation','turn_off',entity_id='automation.irrigation_output_watchdog')
        await text('active_cycle','cycle1')
        await svc('automation','turn_on',entity_id='automation.irrigation_output_watchdog')
        await until(lambda: state('input_text.irrigation_active_cycle')=='',2)
        check('reenable.existing_residual', True)
        await until(quiet)
        # Stop guard suppresses CANCEL, but release must wake it immediately.
        await boolean('stop_in_progress',True)
        await text('active_switch','switch.kloggy_fixture_zone1')
        h.states.async_set('switch.kloggy_fixture_zone1','on')
        first=len(calls)
        await asyncio.sleep(.2)
        check('stop.guard', len(calls)==first)
        began=time.monotonic()
        await boolean('stop_in_progress',False)
        await until(lambda: state('switch.kloggy_fixture_zone1') == 'off',2)
        check('stop.release.event_response', time.monotonic()-began < 2)
        await until(quiet)
        # No acknowledgement / unavailable output must retain its snapshot and retry.
        faults[('turn_off','switch.kloggy_fixture_zone1')]='ignore'
        h.states.async_set('switch.kloggy_fixture_zone1','unavailable')
        await text('active_switch','switch.kloggy_fixture_zone1')
        first=len(calls)
        await until(lambda: state('input_boolean.irrigation_stop_in_progress') == 'on', 2)
        await asyncio.sleep(5.3)
        check('communication.no_blind_retry_and_snapshot_retention',
              state('input_text.irrigation_active_switch') == 'switch.kloggy_fixture_zone1'
              and len(calls) == first)
        faults.clear()
        h.states.async_set('switch.kloggy_fixture_zone1', 'on')
        await until(lambda: state('input_text.irrigation_active_switch')=='', 24)
        check('communication.recovery', state('switch.kloggy_fixture_zone1')=='off')
        await until(quiet)
        # The serialized runner must survive a recoverable CANCEL service error.
        original=h.services.async_services()['script']['irrigation_cancel_irrigation']
        failures=[]
        async def fail_once(call):
            failures.append(True)
            raise RuntimeError('Injected CANCEL failure before stop ownership')
        h.services.async_register('script','irrigation_cancel_irrigation',fail_once)
        await text('active_cycle','cycle1')
        await until(lambda: bool(failures),2)
        h.services.async_register('script','irrigation_cancel_irrigation',original.job.target,schema=original.schema,supports_response=original.supports_response)
        await until(lambda: state('input_text.irrigation_active_cycle')=='',7)
        check('cancel.service_failure.retry', True)
        await until(quiet)
        # Repeated start/stop boundaries exercise queue coalescing and cleanup.
        await number('cycle3_zone1_duration',60)
        # Restore normal Master ON setup after the deliberately disabled starter.
        await boolean('master_control_switch',False)
        await asyncio.sleep(.2)
        await until(quiet)
        for n in range(6):
            await boolean('master_control_switch',True)
            await asyncio.sleep(.05)
            await active()
            await boolean('master_control_switch',False)
            await until(quiet)
            check(f'race.start_stop.{n}', state('switch.kloggy_fixture_zone1')=='off' and state('script.irrigation_run_a_cycle')=='off')
        await idle_check('idle.after_cleanup.no_periodic_evaluation')
        check('outputs.virtual_only', all(e.startswith('switch.kloggy_fixture_zone') for _,e in calls))
    finally:
        faults.clear()
        (ROOT/'tests/watchdog_timeline_results.json').write_text(json.dumps(timeline,indent=2))
        await boolean('disable_switches',True)
        await h.async_stop()


async def restart_case():
    # Seed a crash-restored helper file, then use HA's real RestoreEntity loader.
    root=Path(tempfile.mkdtemp(prefix='watchdog-restore-'))
    (root/'.storage').mkdir()
    now=datetime.now(timezone.utc).isoformat()
    values={'input_boolean.irrigation_master_control_switch':'on',
            'input_boolean.irrigation_disable_switches':'off',
            'input_boolean.irrigation_output_mode_initialized':'on',
            'input_boolean.irrigation_stop_in_progress':'on',
            'input_text.irrigation_active_switch':'switch.kloggy_fixture_zone1',
            'input_text.irrigation_active_cycle':'cycle3',
            'input_text.irrigation_zone1_switch_entity_id':'switch.kloggy_fixture_zone1'}
    data=[{'state':State(e,s).as_dict(),'last_seen':now} for e,s in values.items()]
    (root/'.storage/core.restore_state').write_text(json.dumps({'version':1,'minor_version':1,'key':'core.restore_state','data':data},default=str))
    h,calls=await create_hass(root,output_states={'switch.kloggy_fixture_zone1':'on'})
    try:
        await until(lambda: h.states.get('input_text.irrigation_active_switch').state=='')
        check('restart.restored_output_closed', h.states.get('switch.kloggy_fixture_zone1').state=='off' and ['turn_off','switch.kloggy_fixture_zone1'] in calls)
        check('restart.master_and_stop_safe', all(h.states.get(e).state=='off' for e in ['input_boolean.irrigation_master_control_switch','input_boolean.irrigation_stop_in_progress']))
        check('restart.watchdog_armed', h.states.get('automation.irrigation_output_watchdog').state=='on')
    finally:
        await h.async_stop()


async def main():
    hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT/'Garden Irrigation').glob('*.yaml')}
    try:
        await campaign()
        await restart_case()
    except Exception as exc:
        RESULTS.append({'id':'unhandled', 'passed':False, 'detail':repr(exc)})
        raise
    finally:
        report={'ha_version':HA_VERSION,'layer':'native HA, virtual outputs; no physical valve validation',
                'results':RESULTS,'evaluations':len(EVALUATIONS),
                'source_sha256':hashes}
        (ROOT/'tests/watchdog_results.json').write_text(json.dumps(report,indent=2)+'\n')


if __name__=='__main__':
    logging.basicConfig(level=logging.WARNING)
    with sandbox_network(), patch.object(Template,'async_render',counted_render):
        asyncio.run(main())
    # Keep the new virtual-relay regression suite under the existing native CI runner.
    subprocess.run([sys.executable, str(Path(__file__).with_name('test_safety_reconciliation.py'))], check=True)
