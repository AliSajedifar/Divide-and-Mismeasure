"""Input-only generation of the 35 new cells; verified passes are never replayed."""
from __future__ import annotations

import argparse
import datetime
import importlib.metadata
from ..resources import PACKAGE, logical_name
import sys
import traceback
from pathlib import Path

from ..petclinic_c0.common import binding, canonical, read, require, sha, write
from . import consumers, dcp, intake, package


def implementation():
    paths=list((PACKAGE/'java_additional5').glob('*.py'))
    paths += [PACKAGE/p for p in ['petclinic_c0/projection.py','petclinic_c0/expected.py','petclinic_c0/common.py','petclinic_c0/intake.py','petclinic_c0/consumers.py',
             'core/text.py','core/relations.py','core/serialization.py','core/r10_occurrences.py','go_adapter/dcp_interpret.py','go_adapter/dcp_sqlcheck.py','javascript_adapter/expected_boundaries.py']]
    members={logical_name(p):binding(p) for p in paths}
    return dict(identity=sha(canonical(members)),working_source=members,source_root=str(PACKAGE),python=sys.executable,
                imported_module=str(Path(package.__file__).resolve()),runtime={n:importlib.metadata.version(n) for n in ('numpy','pyarrow','pandas','jsonschema')},
                git_head=None,condition='TESTED_WORKING_SOURCE_SEPARATE_FROM_GIT_HEAD')


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--work',type=Path,required=True);parser.add_argument('--subjects',nargs='*')
    parser.add_argument('--methods-root', type=Path, required=True, help='Compatible input-only worker source tree')
    args=parser.parse_args()
    work=args.work.resolve();methods=args.methods_root.resolve(strict=True)
    selected=read(work/'request/03_SELECTED_SUBJECTS_AND_DESTINATIONS.json');impl=implementation()
    write(work/'implementation.json',impl)
    for sel in selected['subjects']:
        s=sel['subject_id']
        if args.subjects and s not in args.subjects:continue
        completed=[m for m in package.METHODS if (work/'status'/s/(m+'.json')).exists() and read(work/'status'/s/(m+'.json'))['ready']]
        if len(completed)==7:continue
        print(s + ': authenticating native input', flush=True)
        c = intake.context(work/'request', sel, work)
        require(c.selected==sel,'local context subject binding')
        p,e=package.prepare(c)
        try:
            schema=dcp.derive(c,work);dcp.verify_schema(schema,c,work);schema_error=None
        except Exception as error:
            schema=None;schema_error=str(error);write(work/'checks'/(s+'-dcp-failure.json'),dict(error=str(error),traceback=traceback.format_exc()))
        for method in package.METHODS:
            if method in completed:continue
            root=work/'prepared/java'/method/s/'package'
            status=dict(subject=s,method=method,language='java',state='NOT_STARTED',emitted=False,ready=False,blocked=False,failed=False,
                        package=str(root),destination_relative=f'java/{method}/{s}/package',parser_relative=sel['parser_destination_relative'],
                        input_boundary='PREPARED_INPUT_ONLY',model_status='NOT_RUN',condition=package.CONDITION)
            try:
                if method=='data-centric' and not schema:raise ValueError('DCP source evidence: '+str(schema_error))
                require(not root.exists(),'Immutable attempted package exists; preserve and inspect before any successor')
                package.emit(root,method,c,p,impl,schema);status['emitted']=True
                verified=package.verify(root,method,c,e,impl,work)
                checked=consumers.check(root,method,c,e,methods)
                receipt=work/'checks'/s/(method+'-verification.json');check=work/'checks'/s/(method+'-no-model.json')
                write(receipt,verified);write(check,checked)
                status.update(state='READY_PREPARED_INPUT_WITH_EXPLICIT_LIMITS',ready=True,manifest=binding(root/'manifest.json'),
                              verification=dict(path=str(receipt),**binding(receipt)),no_model=dict(path=str(check),**binding(check)),
                              axis_count=verified['axis_count'],shapes=verified['shapes'],native_mode=sel['native_mode'])
            except Exception as error:
                status.update(state='BLOCKED_INPUT_BOUNDARY',blocked=True,error=str(error),next_action='Resolve the exact receiving/input boundary recorded here, preserving this attempted package; publish a new immutable successor.',traceback=traceback.format_exc())
            write(work/'status'/s/(method+'.json'),status)
            print(s+'/'+method+': '+status['state']+(' '+status.get('error','')),flush=True)
        del c,p,e
    rows=[read(work/'status'/s['subject_id']/(m+'.json')) if (work/'status'/s['subject_id']/(m+'.json')).exists() else dict(subject=s['subject_id'],method=m,state='NOT_STARTED',ready=False,emitted=False) for s in selected['subjects'] for m in package.METHODS]
    write(work/'generation-summary.json',dict(utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),slots=rows,planned=35,ready=sum(r['ready'] for r in rows),emitted=sum(r['emitted'] for r in rows)))
    return 0


if __name__=='__main__':raise SystemExit(main())
