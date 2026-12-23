import os,glob,struct
out='_mod_view'
os.makedirs(out,exist_ok=True)
key=struct.pack('<3I',0xACEDDEAD,0xACEDDEAD,0xACEDDEAD)
def dec_nova(d):
 if len(d)<4 or d[-4:]!=b'NoVa': return d
 buf=bytearray(d[:-4]); eax,ebp=0xFADE2BAD,0xACE4DEAD
 for i in range(0,len(buf)-7,8):
  eax=((eax<<9)|(eax>>23))&0xFFFFFFFF
  eax=(eax+((0xFFFFFFFF if (eax&0x80000000) else 0)&0x001ABB09))&0xFFFFFFFF
  ebp=((ebp>>1)|((ebp&1)<<31))&0xFFFFFFFF
  b0=struct.unpack_from('<I',buf,i)[0]^eax
  b0=(b0&0xFFFF0000)|((b0&0xFF)<<8)|((b0>>8)&0xFF)
  b1=struct.unpack_from('<I',buf,i+4)[0]^ebp
  b1=((b1>>16)|(b1<<16))&0xFFFFFFFF
  struct.pack_into('<II',buf,i,b0,b1)
 return bytes(buf).rstrip(b'\x00')
def dec_lzp(d):
 w,h=struct.unpack('<II',d[4:12]); pal=list(d[12:780])
 if max(pal)<=63: pal=[min(255,c*4) for c in pal]
 p=1808 if d[780:784]==b'CerP' else 780; bits=int.from_bytes(d[p:],'little')
 bp,cl,nc,tb,res,pr=0,9,0x102,{i:bytes([i]) for i in range(256)},bytearray(),b''
 while len(res)<w*h:
  c=(bits>>bp)&((1<<cl)-1); bp+=cl
  if c==0x101: break
  if c==0x100: cl,nc,pr,tb=9,0x102,b'',{i:bytes([i]) for i in range(256)}; continue
  e=tb[c] if c in tb else pr+pr[:1]; res.extend(e)
  if pr and nc<4096: tb[nc]=pr+e[:1]; nc+=1; cl+=1 if (nc>=(1<<cl) and cl<12) else 0
  pr=e
 return w,h,pal,bytes(res[:w*h])
def save_bmp(fn,w,h,pal,px):
 pad=(4-(w%4))%4
 rows=b''.join(px[y*w:(y+1)*w]+b'\x00'*pad for y in range(h-1,-1,-1))
 bgra=b''.join(bytes([pal[i*3+2],pal[i*3+1],pal[i*3],0]) for i in range(256))
 open(fn,'wb').write(struct.pack('<2sIHHI IIIHHIIIIII',b'BM',1078+len(rows),0,0,1078,40,w,h,1,8,0,len(rows),2835,2835,256,0)+bgra+rows)
for p in glob.glob('Game/*.RES'):
 f=open(p,'rb'); cnt=struct.unpack('<I',f.read(16)[12:16])[0]; raw=f.read(cnt*16); sz=os.path.getsize(p)
 ents=[(bytes(a^b for a,b in zip(raw[i:i+12],key)).rstrip(b'\0').decode('ascii','ignore').strip(),struct.unpack('<I',raw[i+12:i+16])[0]) for i in range(0,cnt*16,16)]
 for i,(n,off) in enumerate(ents):
  if n.upper().endswith(('.PCX','.TXT')):
   f.seek(off); d=f.read((ents[i+1][1] if i+1<len(ents) else sz)-off); dst=os.path.join(out,n)
   if d[:4]==b'LZP1':
    w,h,pal,px=dec_lzp(d)
    save_bmp(dst+'.bmp',w,h,pal,px) if n.upper().endswith('.PCX') else open(dst,'wb').write(px)
   else:
    open(dst,'wb').write(dec_nova(d))
print('Done ->',out)
