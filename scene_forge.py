#!/usr/bin/env python3
"""SCENE FORGE — parallel on-demand scene renderer.
POST /render {"title":"...","scenes":["city","hero","fight","finale","button"],"duration":36}
GET  /status/<id>   -> {"status":"rendering|done|error","progress":0-1,"file":"..."}
GET  /file/<id>     -> the .mp4
GET  /              -> render gallery
Worker thread renders in background — submit and walk away."""
import json, os, queue, threading, time, math, random, subprocess, uuid, sys
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from PIL import Image, ImageDraw, ImageFont, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'renders'); os.makedirs(OUT, exist_ok=True)
DNA_DIR = os.path.join(HERE, 'dna')
JOBS = {}
Q = queue.Queue()

def load_dna(ref):
    """ref = dna id (filename stem) or absolute path to .json"""
    for cand in (ref if ref.endswith('.json') else ref + '.json',
                 os.path.join(DNA_DIR, ref + '.json'),
                 os.path.join(DNA_DIR, os.path.basename(ref) + '.json')):
        if os.path.exists(cand):
            return json.load(open(cand))
    return None

def hex2rgb(h):
    h = h.lstrip('#'); return tuple(int(h[i:i+2],16) for i in (0,2,4))

W, H, FPS = 960, 540, 24
LH = int(H * (1 - 1/2.39) / 2)
AY, AH = LH, H - 2*LH

try:
    FONT = ImageFont.truetype("consola.ttf", 26); FONT_S = ImageFont.truetype("consola.ttf", 15)
except Exception:
    FONT = FONT_S = ImageFont.load_default()

def skyline(seed, base_y, col, win_col):
    rnd = random.Random(seed); img = Image.new('RGB', (W, AH), (0,0,0)); d = ImageDraw.Draw(img)
    x = -20
    while x < W + 40:
        bw = rnd.randint(30,90); bh = rnd.randint(60, int(AH*0.9))
        d.rectangle([x, base_y-bh, x+bw, base_y], fill=col)
        for wy in range(base_y-bh+8, base_y-8, 14):
            for wx in range(x+5, x+bw-6, 12):
                if rnd.random() < 0.28:
                    d.rectangle([wx, wy, wx+4, wy+6], fill=win_col if rnd.random()>0.06 else (60,30,30))
        x += bw + rnd.randint(4,18)
    return img

FAR = skyline(11, AY+AH-60, (14,14,34), (255,214,96))
NEAR = skyline(23, AY+AH-10, (6,6,16), (255,140,60))
def _mask(im): return im.convert('L').point(lambda v: 255 if v > 12 else 0)
FAR_M, NEAR_M = _mask(FAR), _mask(NEAR)

def person(d, x, y, s, col=(232,232,255), rim=None):
    head=s*0.14; torso=s*0.42; leg=s*0.44
    d.ellipse([x-head/2,y-s,x+head/2,y-s+head], fill=col)
    d.rectangle([x-s*0.11,y-s+head,x+s*0.11,y-s+head+torso], fill=col)
    d.rectangle([x-s*0.10,y-s+head+torso,x-s*0.015,y-leg*0.5], fill=col)
    d.rectangle([x+s*0.015,y-s+head+torso,x+s*0.10,y-leg*0.5], fill=col)
    if rim: d.line([x+head/2,y-s+2,x+head/2,y-s+head*0.5], fill=rim, width=2)

def title(d, text, sub='', alpha=255):
    d.rectangle([0,AY,W,AY+AH], fill=(0,0,0))
    d.text((W//2,AY+AH//2-30), text, font=FONT, fill=(255,45,85,alpha), anchor='mm')
    if sub: d.text((W//2,AY+AH//2+15), sub, font=FONT_S, fill=(255,179,193,alpha), anchor='mm')

SCENES = ['city','hero','fight','finale','button']

def render(job):
    jid, spec = job['id'], job['spec']
    scenes = [s for s in spec.get('scenes', SCENES) if s in SCENES] or SCENES
    dna = load_dna(spec['dna']) if spec.get('dna') else None
    # DNA-driven schedule: shot lengths become scene timing, palette becomes grade
    accent = (255,190,90); warm = 0.15; energy = 1.0
    if dna:
        if dna.get('palette'): accent = hex2rgb(dna['palette'][0])
        warm = 0.65 if 'WARM' in dna.get('analysis',{}).get('palette_mood','') else 0.15
        try: energy = max(0.4, min(2.5, 10 ** (dna.get('mean_volume_db',-30)/50)))
        except Exception: energy = 1.0
        shots = [max(0.5, s) for s in dna.get('shot_lengths',[])]
    else:
        shots = []
    total = spec.get('duration') or (dna['probe']['duration'] if dna else 36)
    total = max(4, int(total))
    if shots:
        scale = total / sum(shots)
        segs = [(scenes[i % len(scenes)], s*scale) for i, s in enumerate(shots)]
    else:
        per = max(3, total // len(scenes))
        segs = [(s, float(per)) for s in scenes]
        total = int(sum(d for _, d in segs))
    # cumulative bounds for O(1) lookup
    bounds = [0.0]
    for _, dd in segs: bounds.append(bounds[-1] + dd)
    nf = int(total * FPS)
    out = os.path.join(OUT, jid + '.mp4')
    ff = subprocess.Popen(['ffmpeg','-y','-f','rawvideo','-pix_fmt','rgb24','-s',f'{W}x{H}',
        '-r',str(FPS),'-i','-','-c:v','libx264','-pix_fmt','yuv420p','-crf','20',out],
        stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    rnd = random.Random(hash(jid) & 0xffff)
    parts = []
    try:
        for f in range(nf):
            t = f/FPS
            # which scene (DNA schedule or uniform)
            import bisect
            idx = max(0, bisect.bisect_right(bounds, t) - 1)
            idx = min(idx, len(segs)-1)
            sc, seg_dur = segs[idx]; lt = t - bounds[idx]
            img = Image.new('RGB',(W,H),(0,0,0)); d = ImageDraw.Draw(img)
            d.rectangle([0,0,W,LH],fill=(0,0,0)); d.rectangle([0,H-LH,W,H],fill=(0,0,0))
            # sky
            sw = max(warm, 0.65) if sc=='finale' else warm
            for y in range(AH):
                k=y/AH
                d.line([0,AY+y,W,AY+y], fill=(int(4+sw*40*k),int(6+sw*8*k),int(18+sw*5*(1-k))))
            pan = int((lt/seg_dur)*120) if sc=='city' else 0
            img.paste(FAR,(int(-pan*0.5),AY),FAR_M)
            img.paste(NEAR,(int(-pan),AY),NEAR_M)
            d = ImageDraw.Draw(img)
            ground = AY+AH-10
            if sc in ('hero','fight','finale','button'):
                hx = W*0.33 + (lt*25 if sc=='button' else (-lt*30 if sc=='hero' else 0))
                hy = ground - abs(math.sin(lt*8))*5 if sc=='button' else ground
                person(d, hx, hy, 150, rim=accent)
            if sc=='fight':
                if rnd.random()<0.4*energy:
                    for i in range(int(30*energy)):
                        a=rnd.random()*6.28; dd=lt*160*(0.4+rnd.random())
                        px=W*0.55+math.cos(a)*dd; py=ground-140+math.sin(a)*dd*0.6
                        r=max(1,8-lt*2); d.ellipse([px-r,py-r,px+r,py+r],fill=(255,180,60))
                if lt<0.8:
                    for _ in range(150): d.point((rnd.randint(0,W),rnd.randint(AH,H)),fill=(255,255,255))
            if sc=='finale' and lt<1.0:
                fl=max(0,1-lt*3); img=Image.blend(img,Image.new('RGB',(W,H),(255,240,200)),fl*0.7); d=ImageDraw.Draw(img)
                d.rectangle([0,0,W,LH],fill=(0,0,0)); d.rectangle([0,H-LH,W,H],fill=(0,0,0))
            if sc=='button':
                fade=min(1.0,lt/max(1,per-2))
                if fade>0:
                    img=Image.blend(img,Image.new('RGB',(W,H),(0,0,0)),fade*0.9); d=ImageDraw.Draw(img)
                    d.rectangle([0,0,W,LH],fill=(0,0,0)); d.rectangle([0,H-LH,W,H],fill=(0,0,0))
            # grain + vignette
            px=img.load()
            for _ in range(700):
                x,y=rnd.randint(0,W-1),rnd.randint(0,H-1); v=rnd.randint(-16,16)
                r0,g0,b0=px[x,y]; px[x,y]=(max(0,min(255,r0+v)),max(0,min(255,g0+v)),max(0,min(255,b0+v)))
            vig=Image.new('L',(W,H),0); vd=ImageDraw.Draw(vig)
            vd.ellipse([-W*0.3,-H*0.4,W*1.3,H*1.4],fill=255)
            vig=vig.filter(ImageFilter.GaussianBlur(120))
            img=Image.composite(img,Image.new('RGB',(W,H),(0,0,0)),vig.point(lambda v:255-v//3))
            d=ImageDraw.Draw(img)
            if f==0 and spec.get('title'):
                title(d, spec['title'], 'A SCENE FORGE CUT')
            if sc=='fight' and lt<1.5: title(d,'THE HIT','')
            ff.stdin.write(img.tobytes())
            JOBS[jid]['progress']=round(f/nf,3); JOBS[jid]['scene']=sc
            if f % (FPS*5)==0: JOBS[jid]['pct']=int(f/nf*100)
        ff.stdin.close(); ff.wait()
        JOBS[jid].update(status='done', file='/file/'+jid, pct=100)
    except Exception as e:
        try: ff.stdin.close(); ff.kill()
        except Exception: pass
        JOBS[jid].update(status='error', error=str(e)[:200])

WORKERS = int(os.environ.get('RENDER_WORKERS', '4'))
def worker():
    while True:
        job = Q.get(); render(job); Q.task_done()
for _ in range(WORKERS):
    threading.Thread(target=worker, daemon=True).start()
print(f'SCENE FORGE -> http://localhost:8898  [{WORKERS} parallel workers]', flush=True)

GALLERY = """<!doctype html><meta charset=utf-8><title>SCENE FORGE</title>
<body style="background:#0a0a14;color:#eee;font-family:monospace;padding:30px">
<h1 style="color:#ff2d55">🎬 SCENE FORGE</h1>
<form method=post action=/render style="margin:20px 0">
<input name=title placeholder="TITLE" style="background:#111;color:#eee;border:1px solid #ff2d55;padding:8px;width:300px">
<button style="background:#ff2d55;color:#fff;border:0;padding:9px 20px;cursor:pointer">RENDER →</button></form>
<p style="color:#888">POST /render {"title":"X","scenes":["city","hero","fight","finale","button"],"duration":36}</p>
<hr style="border-color:#333">__JOBS__"""

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def _send(self,code,body,ct='text/html'):
        b=body.encode() if isinstance(body,str) else body
        self.send_response(code); self.send_header('Content-Type',ct)
        self.send_header('Content-Length',str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        p=urlparse(self.path).path
        if p=='/':
            rows=''.join(f'<p><a style="color:#ffd60a" href="/file/{j}">{j}</a> — {JOBS[j].get("status","?")} {JOBS[j].get("pct","")}% {JOBS[j].get("title","")}</p>'
                         for j in sorted(JOBS, key=lambda k:JOBS[k].get('ts',0), reverse=True))
            self._send(200,GALLERY.replace('__JOBS__',rows or '<p style=color:#666>no renders yet</p>'))
        elif p.startswith('/status/'):
            jid=p.split('/')[-1]; j=JOBS.get(jid)
            self._send(200,json.dumps(j or {'status':'unknown'}),'application/json')
        elif p.startswith('/file/'):
            jid=p.split('/')[-1]; fp=os.path.join(OUT,jid+'.mp4')
            if os.path.exists(fp):
                data=open(fp,'rb').read()
                self.send_response(200); self.send_header('Content-Type','video/mp4')
                self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)
            else: self._send(404,'not ready')
        elif p.startswith('/renders/'):
            fp=os.path.join(OUT,os.path.basename(p))
            if os.path.exists(fp):
                data=open(fp,'rb').read()
                self.send_response(200); self.send_header('Content-Type','video/mp4')
                self.send_header('Content-Length',str(len(data))); self.end_headers(); self.wfile.write(data)
            else: self._send(404,'not found')
        else: self._send(404,'nf')
    def do_POST(self):
        p=urlparse(self.path).path
        if p=='/render':
            n=int(self.headers.get('Content-Length',0)); raw=self.rfile.read(n)
            try: spec=json.loads(raw) if raw else {}
            except Exception:
                spec={k:v for k,v in parse_qs(raw.decode()).items()}
            jid=uuid.uuid4().hex[:8]
            spec['title']=spec.get('title') or 'UNTITLED'
            JOBS[jid]={'id':jid,'spec':spec,'status':'queued','progress':0,'pct':0,'ts':time.time(),'title':spec['title']}
            Q.put({'id':jid,'spec':spec})
            self._send(200,json.dumps({'id':jid,'status':'queued','check':f'/status/{jid}','file':f'/file/{jid}'}),'application/json')
        else: self._send(404,'nf')

if __name__=='__main__':
    print(f'SCENE FORGE live -> http://localhost:8898 [{WORKERS} workers]', flush=True)
    ThreadingHTTPServer(('127.0.0.1',8898),Handler).serve_forever()
