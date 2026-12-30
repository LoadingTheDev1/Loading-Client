# Draws loading.png, the picture the exe shows while it unpacks itself.
import os
from PIL import Image, ImageDraw, ImageFont
B,W,H=4,360,104; im=Image.new('RGB',(W*B,H*B),'#131316'); d=ImageDraw.Draw(im); d.rectangle((0,0,W*B-1,H*B-1),outline='#303034',width=B)
n=48*B; shades=(255,229,204,153,128,102,89,77,64,51,40,40)
for i,s in enumerate(shades):
    bar=Image.new('L',(n,n),0); ImageDraw.Draw(bar).rounded_rectangle((n*.70,n*.4625,n*.94,n*.5375),n*.02,fill=255); im.paste((s,)*3,(24*B,28*B),bar.rotate(30*i,Image.BICUBIC))
f=lambda name,size: ImageFont.truetype(os.environ['WINDIR']+'/Fonts/'+name,size*B)
d.text((92*B,H*B//2),'Loading Client',font=f('segoeuib.ttf',18),fill='#ffffff',anchor='lm'); x=92*B+d.textlength('Loading Client ',font=f('segoeuib.ttf',18))
d.text((x,H*B//2),'(actually)',font=f('segoeui.ttf',16),fill='#9a9da6',anchor='lm')
im.resize((W,H),Image.LANCZOS).save(os.path.dirname(os.path.abspath(__file__))+'/loading.png')
