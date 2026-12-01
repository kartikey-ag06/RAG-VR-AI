import json, urllib.request, uuid, base64, io
import numpy as np
from PIL import Image, ImageDraw
B="http://127.0.0.1:8770"; A={"X-VR-Token":"adm-test-123456789012345678","Content-Type":"application/json"}
op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
def call(m,p,body=None,h=A):
    return json.loads(op.open(urllib.request.Request(B+p,method=m,headers=h,data=json.dumps(body).encode() if body is not None else None)).read())
S="/api/v1/packs/qsr_opening"; T="brew-co"
call("POST","/api/core/tenants",{"id":T,"name":"Brew & Co"}); call("PUT",f"/api/core/tenants/{T}/packs/qsr_opening",{"enabled":True})
def key(n,*sc): k=call("POST","/api/core/keys",{"tenant_id":T,"name":n,"scopes":list(sc)}); return k["key"]["id"],k["secret"]
hq=key("Priya (HQ standards)","qsr_opening:publish","knowledge:read","knowledge:write"); ops=key("Arjun (HQ operations)","qsr_opening:review","knowledge:read")
mgr={n:key(n,"qsr_opening:operate","knowledge:read","ai:vision") for n in ("Asha Verma","Ravi Kumar","Meena Iyer","Joseph D'Souza","Fatima Khan")}
H=lambda s:{"Authorization":"Bearer "+s,"Content-Type":"application/json"}
std=call("GET",S+"/standards",h=H(hq[1]))["standards"]
body={k:std[k] for k in ("timezone","deadline","stations")}; body["deadline"]="23:00"; body["campaign"]={"name":"Winter Mocha","details":"Poster at the counter, menu insert on every table","ends_on":"2026-12-31"}
call("PUT",S+"/standards",body,h=H(hq[1]))
stores=[("indiranagar","Indiranagar","Bengaluru",12.9784,77.6408,"Asha Verma"),("koramangala","Koramangala","Bengaluru",12.9352,77.6245,"Ravi Kumar"),
        ("bandra","Bandra West","Mumbai",19.0596,72.8295,"Meena Iyer"),("cyber-hub","Cyber Hub","Gurugram",28.4950,77.0895,"Joseph D'Souza"),
        ("hsr","HSR Layout","Bengaluru",12.9116,77.6389,"Fatima Khan")]
for sid,n,c,la,lo,m in stores: call("PUT",S+f"/stores/{sid}",{"name":n,"city":c,"lat":la,"lon":lo,"radius_m":300,"managers":[mgr[m][0]]},h=H(hq[1]))
def pic(seed,label):
    rng=np.random.default_rng(seed); arr=rng.integers(50,210,(480,640,3),dtype=np.uint8); im=Image.fromarray(arr)
    d=ImageDraw.Draw(im); d.rectangle((170,170,470,310),fill=(30,30,30)); d.text((200,220),label,fill=(255,255,255))
    b=io.BytesIO(); im.save(b,"JPEG",quality=85); return base64.b64encode(b.getvalue()).decode()
PASS={"counter":True,"promo":True,"espresso":True,"chiller":3.0,"prep":None,"handwash":True}
seed=[1]
def walk(name, lat, lon, values, submit=True):
    h=H(mgr[name][1]); it=call("POST",S+"/openings",{"location":{"lat":lat,"lon":lon,"accuracy_m":20}},h=h)
    dot=it["expected"]["prep"].split()[-1]
    for st,v in {**PASS,**values}.items():
        if v is None: v=dot
        seed[0]+=1; it=call("PUT",S+f"/openings/{it['id']}/stations/{st}",{"id":str(uuid.uuid4()),"revision":it["revision"],"jpeg":pic(seed[0],st),"observation":v},h=h)
    if submit: it=call("POST",S+f"/openings/{it['id']}/submit",{"revision":it["revision"]},h=h)
    return it
walk("Asha Verma",12.9785,77.6409,{})
r=walk("Ravi Kumar",12.9353,77.6246,{"chiller":7.0})
h=H(mgr["Meena Iyer"][1]); it=call("POST",S+"/openings",{"location":{"lat":19.0597,"lon":72.8296,"accuracy_m":30}},h=h)
for st in ("counter","promo"):
    seed[0]+=1; it=call("PUT",S+f"/openings/{it['id']}/stations/{st}",{"id":str(uuid.uuid4()),"revision":it["revision"],"jpeg":pic(seed[0],st),"observation":True},h=h)
json.dump({"hq":hq[1],"ops":ops[1],"fatima":mgr["Fatima Khan"][1],"asha":mgr["Asha Verma"][1]},open("/tmp/qkeys.json","w"))
print("seeded; board:", [(x["store"]["name"],x["rag"],x["reason"]) for x in call("GET",S+"/board",h=H(ops[1]))["stores"]])
