import subprocess, os
from PIL import Image
SRC="../build/img/"; OUT="assets/"; os.makedirs(OUT,exist_ok=True)
S=1.3
def fit(src,W,H,px=.5,py=.5):
    im=Image.open(SRC+src).convert("RGB"); w,h=im.size
    sc=max(W/w,H/h); im=im.resize((round(w*sc),round(h*sc)),Image.LANCZOS)
    x=round((im.width-W)*px); y=round((im.height-H)*py)
    return im.crop((x,y,x+W,y+H))
def poly_png(name,src,W,H,pts,px=.5,py=.5,stripe=None,photo_off=(0,0),photo_size=None):
    Wp,Hp=round(W*S),round(H*S)
    canvas=Image.new("RGBA",(Wp,Hp),(0,0,0,0))
    from PIL import ImageDraw
    if stripe:
        d=ImageDraw.Draw(canvas); d.polygon([(x*S,y*S) for x,y in stripe],fill=(252,181,1,255))
    pw,ph=photo_size or (W,H)
    ph_img=fit(src,round(pw*S),round(ph*S),px,py).convert("RGBA")
    mask=Image.new("L",(Wp,Hp),0); ImageDraw.Draw(mask).polygon([(x*S,y*S) for x,y in pts],fill=255)
    layer=Image.new("RGBA",(Wp,Hp),(0,0,0,0)); layer.paste(ph_img,(round(photo_off[0]*S),round(photo_off[1]*S)))
    canvas.paste(layer,(0,0),mask)
    canvas.save(OUT+name+".png",optimize=True)
# cover: canvas x 640..1440
poly_png("cover","carwash.jpg",800,810,[(210,0),(800,0),(800,810),(60,810)],px=.28,stripe=[(170,0),(186,0),(36,810),(20,810)],photo_off=(60,0),photo_size=(740,810))
poly_png("about","hero5.jpg",620,810,[(110,0),(620,0),(620,810),(0,810)],px=.42)
poly_png("offer","star.jpg",640,810,[(110,0),(640,0),(640,810),(0,810)],px=.62)
poly_png("go","hero1.jpg",600,810,[(110,0),(600,0),(600,810),(0,810)],px=.7)
poly_png("sup","banner.jpg",560,230,[(90,0),(560,0),(560,230),(0,230)],py=.4)
# service crops (293x155 @2x)
for n,s in [("jet","jet.jpg"),("star","star.jpg"),("waterless","waterless.jpg"),("deep","deep.jpg")]:
    fit(s,586,310,.5,.4).save(OUT+"svc_"+n+".jpg",quality=86)
import shutil; shutil.copy(SRC+"logo.png",OUT+"logo.png"); shutil.copy(SRC+"mark.png",OUT+"mark.png")
