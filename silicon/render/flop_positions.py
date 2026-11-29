"""Placed position, register and bay of every scan flip-flop, in scan-chain order.

usage: python flop_positions.py <dir with 6_final.v and 6_final.def> <out.json>
Output rows: [x, y, register, bay], x and y as fractions of the die (y down).
"""
import re, json, sys
D=sys.argv[1].rstrip('/')+'/'
v=open(D+'6_final.v').read()
cells=re.findall(r'\n\s*(sky130_fd_sc_hd__\w+)\s+(\S+)\s*\((.*?)\);',v,re.S)
flops={}; qnet={}; buf={}; fwd={}
for typ,inst,body in cells:
    pins=dict((p,n.strip()) for p,n in re.findall(r'\.(\w+)\(([^()]*)\)',body))
    if '__sdf' in typ:
        flops[inst]=pins; qnet[pins['Q']]=inst
    elif re.search(r'__(buf|clkbuf|dlygate|dlymetal)',typ) and 'A' in pins and 'X' in pins:
        buf[pins['X']]=pins['A']; fwd.setdefault(pins['A'],[]).append(pins['X'])
def src(n):
    seen=0
    while n not in qnet and n in buf and seen<20: n=buf[n]; seen+=1
    return n
nxt={}
for f,p in flops.items():
    s=src(p['SCD'])
    nxt[s]=f
pos={}
for m in re.finditer(r'-\s+(\S+)\s+sky130_fd_sc_hd__(\S+)\s+\+\s+\w+\s+\(\s*(\d+)\s+(\d+)\s*\)',open(D+'6_final.def').read()):
    pos[m.group(1)]=(int(m.group(3)),int(m.group(4)),m.group(2))
start=[k for k in nxt if k not in qnet]
print('chain starts',start[:5])
order=[]; cur=nxt.get('scan_in') or nxt[start[0]]
while cur and cur not in order:
    order.append(cur); cur=nxt.get(flops[cur]['Q'])
print(len(order),'of',len(flops))
DIE=530980
out=[]
for f in order:
    q=flops[f]['Q']; name=q.lstrip('\\').strip()
    if not re.match(r'\w+\[\d+\]$', name):        # Q renamed by a buffer: take the register name it drives
        for x in fwd.get(q, []):
            nx=x.lstrip('\\').strip()
            if re.match(r'\w+\[\d+\]$', nx): name=nx; break
    m=re.match(r'(\w+)\[(\d+)\]',name)
    kind,bit=(m.group(1),int(m.group(2))) if m else (name,0)
    bay={'cnt':bit//13,'streak':bit//2,'stable':bit}.get(kind,-1)
    x,y,t=pos[f]
    out.append([round(x/DIE,5),round(1-(y+2720)/DIE,5),kind,bay])
from collections import Counter; print(Counter(o[2] for o in out).most_common(12))
json.dump(out,open(sys.argv[2],'w'),separators=(',',':'))
