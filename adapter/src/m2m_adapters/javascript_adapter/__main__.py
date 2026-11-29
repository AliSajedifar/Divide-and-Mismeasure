"""Source-checkout CLI for bounded JavaScript input generation only."""
import argparse
import datetime
import time
import traceback
from pathlib import Path
from .policy import METHODS,SUBJECTS,canonical,read,identity,check
from .native import Native,hold_readonly
from .projection import produce
from .expected import reconstruct
from .dcp import collect
from .dcp_expected import reconstruct_dcp
from .package import write_package,verify_package
from .custody import dependencies,freeze,final_guard

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--intake',type=Path,required=True);parser.add_argument('--evidence',type=Path,required=True);parser.add_argument('--outputs',type=Path,required=True);parser.add_argument('--subjects',nargs='+',choices=SUBJECTS,default=list(SUBJECTS));parser.add_argument('--methods',nargs='+',choices=METHODS,default=list(METHODS));args=parser.parse_args()
    args.intake=args.intake.resolve();args.evidence=args.evidence.resolve();args.outputs=args.outputs.resolve()
    args.outputs.mkdir(parents=True,exist_ok=True);selection_path=args.outputs/'selection.json';inputs=read(args.intake/'INPUT_AND_READSET.json');ids={s['short_name']:s['subject_id'] for s in inputs['subjects']}
    selection=read(selection_path) if selection_path.exists() else {'format':'JS_SEVEN_BY_FIVE_CURRENT_SELECTION_V1','cells':[{'subject':ids[s],'short_name':s,'method':m,'status':'NOT_STARTED','attempts':[]} for s in SUBJECTS for m in METHODS]}
    dep=dependencies(args.evidence,args.intake);locks=[hold_readonly(p) for p in dep];implementation=freeze(dep,args.evidence/'implementation-snapshots');(args.evidence/'FINAL_IMPLEMENTATION_BINDING.json').write_bytes(canonical(implementation))
    def checkpoint():selection_path.write_bytes(canonical(selection))
    checkpoint();overall=time.monotonic()
    for subject in args.subjects:
        started=time.monotonic();native=None;attempt=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ');evidence=args.evidence/'observations'/subject/attempt;evidence.mkdir(parents=True)
        try:
            native=Native(args.intake,subject,evidence);projected=produce(native);expected=reconstruct(native)
            (evidence/'writer-observation.json').write_bytes(canonical(projected['observation']));(evidence/'independent-observation.json').write_bytes(canonical(expected['observation']))
            schema=independent_schema=None;dcp_error=None
            if 'data-centric' in args.methods and subject!='decent':
                try:
                    schema=collect(native,args.evidence/'dependency-source');independent_schema=reconstruct_dcp(native,args.evidence/'dependency-source')
                    check(schema==independent_schema,'independent DCP reconstruction mismatch');(evidence/'dcp-source-observation.json').write_bytes(canonical(independent_schema))
                except Exception:dcp_error=traceback.format_exc();(evidence/'DCP_FAILURE.txt').write_text(dcp_error)
            for method in args.methods:
                cell=next(c for c in selection['cells'] if c['short_name']==subject and c['method']==method)
                if cell['status']=='EMITTED_VERIFIED':continue
                if method=='data-centric' and (subject=='decent' or dcp_error):
                    cell.update(status='BLOCKED_MISSING_TENANT_INPUT' if subject=='decent' else 'FAILED_IMPLEMENTATION_CHECK',dependency=read(args.evidence/'DECENT_EVIDENCE_CHECK.json')['owner_input_request'] if subject=='decent' else dcp_error);checkpoint();continue
                stage=args.outputs/'staging'/subject/method/attempt;destination=args.outputs/'packages'/subject/method/attempt;item={'attempt':attempt,'method':method,'subject':ids[subject],'stage':str(stage),'started_utc':datetime.datetime.now(datetime.timezone.utc).isoformat()};work=time.monotonic()
                try:
                    write_package(stage,method,native,projected,schema,implementation)
                    receipt=verify_package(stage,method,native,expected,independent_schema,implementation);receipt['verified_utc']=datetime.datetime.now(datetime.timezone.utc).isoformat();(stage/'verification-receipt.json').write_bytes(canonical(receipt))
                    final_guard(stage,receipt,implementation,dep);destination.parent.mkdir(parents=True,exist_ok=True);check(not destination.exists(),'publication destination already exists');stage.rename(destination)
                    # Immediate readback binds exact published location and terminal bytes.
                    check(identity(destination/'manifest.json')==receipt['manifest'],'published manifest drift');check(read(destination/'verification-receipt.json')==receipt,'published receipt drift')
                    item.update(status='EMITTED_VERIFIED',package=str(destination),manifest=identity(destination/'manifest.json'),receipt=identity(destination/'verification-receipt.json'),implementation_id=implementation['identity'],elapsed_seconds=time.monotonic()-work);cell.update(status='EMITTED_VERIFIED',selected=item);print('EMITTED_VERIFIED',subject,method,flush=True)
                except Exception:
                    item.update(status='FAILED_UNSELECTED',error=traceback.format_exc(),elapsed_seconds=time.monotonic()-work);cell['status']='FAILED_IMPLEMENTATION_CHECK';(evidence/(method+'-failure.txt')).write_text(item['error']);print('FAILED',subject,method,item['error'],flush=True)
                cell['attempts'].append(item);checkpoint()
        except Exception:
            error=traceback.format_exc();(evidence/'SUBJECT_FAILURE.txt').write_text(error);print('SUBJECT_FAILED',subject,error,flush=True)
            for cell in selection['cells']:
                if cell['short_name']==subject and cell['method'] in args.methods and cell['status']!='EMITTED_VERIFIED':cell.update(status='FAILED_CONSUMED_BOUNDARY_CHECK',dependency=error)
            checkpoint()
        finally:
            if native:native.close()
            (evidence/'timing.json').write_bytes(canonical({'elapsed_seconds':time.monotonic()-started}));print('SUBJECT_FINISHED',subject,time.monotonic()-started,flush=True)
    for lock in locks:lock.close()
    (args.evidence/('production-timing-'+datetime.datetime.now(datetime.timezone.utc).strftime('%H%M%S')+'.json')).write_bytes(canonical({'elapsed_seconds':time.monotonic()-overall,'selected':sum(c['status']=='EMITTED_VERIFIED' for c in selection['cells'])}))

if __name__=='__main__':main()
