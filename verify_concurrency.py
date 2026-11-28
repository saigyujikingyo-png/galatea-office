"""Exercise actual HTTP desks and 2, 4, 8 simultaneous task snapshots under a shared update.
The sleeping generator is an extractive reference. This test measures scheduling correctness.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import sys
import threading
import time

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    sys.path.insert(0,str(args.source))
    from central import Central
    from office import desks,request
    from inference import Extractive
    from demo import issue, update, await_state, mail
    args.out.mkdir(exist_ok=False)
    (args.out/'INDEX.md').write_text('Nine controlled event schedules at two synthetic desks; all results and SQLite files are local.\n',encoding='utf-8')
    report=[]
    for count in (2,4,8):
        for watched in (0,count//2,count):
            barrier=threading.Barrier(count+1,timeout=20)
            release=threading.Event()
            class Paused(Extractive):
                def generate(self,run,current):
                    text=super().generate(run,current)
                    if run['version']==1:
                        barrier.wait()
                        if not release.wait(20):raise TimeoutError('release')
                    return text
            engine=Paused()
            tag=f'{count}-tasks-{watched}-related'
            c=Central(args.out/(tag+'.sqlite'),engine,workers=count)
            try:
                with desks(c,0,0) as p:
                    a,b=p['sales'],p['procurement']
                    shared0=update(b,'common','共同交期 12-04',case='Atlas')
                    topics=['common' if i<watched else f'part{i}' for i in range(count)]
                    for t in set(topics)-{'common'}:update(b,t,'局部交期 12-08',case='Atlas')
                    def client(i):
                        port=a if i%2==0 else b
                        receipt=issue(port,'ask',case='Atlas',text='给出本工序交期',topics=[topics[i]],
                                      wait=True,confirmation=None)
                        return i,port,receipt['task']
                    with ThreadPoolExecutor(count) as pool:
                        jobs=list(pool.map(client,range(count)))
                    barrier.wait()
                    shared1=update(b,'common','调整交期 12-09',expected=shared0,case='Atlas')
                    shared2=update(b,'common','最终交期 12-11',expected=shared1,case='Atlas')
                    update(b,'unrelated','外观无变化',case='Atlas')
                    release.set()
                    rows=[]
                    for i,port,job in jobs:
                        rec=await_state(port,job,'answered')
                        received=mail(port,job)
                        states=[v['state'] for v in rec['attempts']]
                        versions=[v['version'] for v in rec['attempts']]
                        should_restart=i<watched
                        ok=(len(received)==1 and ('12-11' if should_restart else '12-08') in received[0]['text']
                            and states==(['obsolete','published'] if should_restart else ['published'])
                            and versions==([1,3] if should_restart else [1]) and
                            (not should_restart or received[0]['evidence']==[shared2]))
                        rows.append(dict(task=job,related=should_restart,states=states,versions=versions,
                                         mail_ids=[m['id'] for m in received],ok=ok))
                    report.append(dict(case=tag,parallel=count,related=watched,rows=rows))
            finally:
                release.set()
                c.stop()
    result=dict(scales=[2,4,8],physical_employee_endpoints=2,backend='extractive-reference',
        schedules=len(report),tasks=sum(len(v['rows']) for v in report),
        related=sum(v['related'] for v in report),
        queries_satisfied=sum(1 for v in report for r in v['rows'] if r['ok']),records=report)
    with (args.out/'result.json').open('x',encoding='utf-8') as f:json.dump(result,f,indent=2)
    print(json.dumps({k:v for k,v in result.items() if k!='records'}))
    return 0 if result['queries_satisfied']==result['tasks'] else 1
if __name__=='__main__': raise SystemExit(main())
