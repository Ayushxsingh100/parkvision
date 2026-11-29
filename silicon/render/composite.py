"""Composite per-layer masks (from layer_mask.py) into a die-photo style render.

Run inside the folder holding m_<layer>.png (full die, 2000 px) and d_<layer>.png
(close-up of 200,230 to 290,290 um, 1800 x 1200 px). See render.sh.
"""
import numpy as np
from PIL import Image, ImageFilter
def mk(prefix,W,H,L,base,spec=0.10,vig=0.22,gain=1.0,seed=3):
    img=np.zeros((H,W,3),np.float32); img[:]=np.array(base)/255
    img+=np.random.default_rng(seed).normal(0,0.008,(H,W,1))
    for n,col,a,b in L:
        im=Image.open(f'{prefix}_{n}.png').convert('L')
        if im.size!=(W,H): im=im.resize((W,H))
        if b: im=im.filter(ImageFilter.GaussianBlur(b))
        m=(np.asarray(im,np.float32)/255)[...,None]*a
        img=img*(1-m)+np.array(col)/255*m
    yy,xx=np.mgrid[0:H,0:W]; yy=yy/H; xx=xx/W
    s=np.exp(-(((xx-0.3)**2+(yy-0.25)**2)/0.18))*spec
    v=1-vig*(((xx-0.5)**2+(yy-0.5)**2)/0.5)
    img=np.clip((img*gain+s[...,None])*v[...,None],0,1)
    img=img**0.9
    return Image.fromarray((img*255).astype(np.uint8))
full=[('nwell',(70,60,110),.3,2),('diff',(70,120,110),.45,1.4),('poly',(170,80,70),.5,1),('li1',(110,100,190),.45,.8),
      ('met1',(70,150,190),.6,.5),('met2',(214,150,70),.75,.3),('met3',(236,196,110),.68,.15),
      ('met4',(225,215,190),.24,0),('met5',(240,232,210),.2,0)]
a=mk('m',2000,2000,full,(34,30,52),gain=1.1)
a.resize((1400,1400),Image.LANCZOS).save('die.jpg',quality=88,optimize=True)
cl=[('nwell',(96,80,140),.4,3),('diff',(80,190,150),.85,1.0),('poly',(220,96,74),.8,.8),
    ('li1',(160,140,240),.45,.8),('met1',(110,180,220),.22,.6),('met2',(240,190,100),.18,.6)]
b=mk('d',1800,1200,cl,(48,42,70),spec=0.08,vig=0.18,gain=1.08,seed=5)
b.resize((1500,1000),Image.LANCZOS).save('die-cells.jpg',quality=88,optimize=True)
