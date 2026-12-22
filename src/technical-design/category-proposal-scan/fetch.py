"""抓取一段期間內的 Cofacts 公開訊息，存成 JSONL（不需要金鑰）。

usage: python3 -I fetch.py <起始 ISO 時間> <結束 ISO 時間> <out.jsonl>
例：python3 -I fetch.py 2026-09-22T00:00:00Z 2026-12-22T00:00:00Z recent.jsonl
"""
import json,sys,time,urllib.request
Q='''query($a:String){ListArticles(filter:{createdAt:{GTE:"%s",LT:"%s"}},orderBy:[{createdAt:DESC}],first:100,after:$a){totalCount pageInfo{firstCursor lastCursor} edges{cursor node{id text articleType createdAt replyRequestCount replyCount articleCategories(status:NORMAL){categoryId aiModel}}}}}'''%(sys.argv[1],sys.argv[2])
def post(v):
    for i in range(5):
        try:
            r=urllib.request.Request('https://api.cofacts.tw/graphql',json.dumps({'query':Q,'variables':v}).encode(),{'content-type':'application/json','x-app-id':'RUMORS_SITE','user-agent':'curl/8'})
            d=json.load(urllib.request.urlopen(r,timeout=60))
            if d.get('data') and d['data'].get('ListArticles'): return d['data']['ListArticles']
            print(d.get('errors'),file=sys.stderr)
        except Exception as e: print(e,getattr(e,'read',lambda:b'')()[:300],file=sys.stderr)
        time.sleep(2**i)
    sys.exit(1)
a=None;n=0
with open(sys.argv[3],'w') as f:
    while 1:
        d=post({'a':a}); E=d['edges']
        if n==0: print('total',d['totalCount'],flush=True)
        for e in E: f.write(json.dumps(e['node'],ensure_ascii=False)+'\n')
        n+=len(E)
        if not E or E[-1]['cursor']==d['pageInfo']['lastCursor']: break
        a=E[-1]['cursor']; time.sleep(.2)
print('got',n)
