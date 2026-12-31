"""Pretend Icom IC-7300 and Kenwood TS-590S on a fake serial line, so tests see exactly what Hamlib sends.
Windows has no fake serial lines, so there it's the same bytes over a local network port."""
import os
import socket
import threading


class Icom:
    model=3073
    def __init__(s): s.b=b""; s.log=[]; s.f=bytes.fromhex("0040071400"); s.m=b"\x01\x02"; s.d=b"\x01\x01"; s.tx=0
    def feed(s,d):
        s.b+=d; out=b""
        while b"\xfd" in s.b:
            x,s.b=s.b.split(b"\xfd",1); out+=x+b"\xfd"; c=x[x.rfind(b"\xfe")+3:]
            if not c: continue
            R=lambda p:b"\xfe\xfe\xe0\x94"+p+b"\xfd"; ok=R(b"\xfb")
            if c[0]==0x03: out+=R(b"\x03"+s.f)
            elif c[0]==0x25 and len(c)==2: out+=R(c+s.f)
            elif c[0]==0x26 and len(c)==2: out+=R(c+s.m[:1]+s.d)
            elif c[0]==0x04: out+=R(b"\x04"+s.m)
            elif c[:2]==b"\x1c\x00": 
                if len(c)==2: out+=R(c+bytes([s.tx]))
                else: s.tx=c[2]; s.log.append("CI-V 1C 00 %02X"%c[2]); out+=ok
            elif c[:2]==b"\x1a\x06" and len(c)==2: out+=R(c+s.d)
            elif c[:2]==b"\x1a\x03" and len(c)==2: out+=R(c+b"\x31")
            elif c[0] in(0x14,0x15,0x16,0x11,0x18,0x0f,0x19,0x07) and len(c)<=2: out+=R(c+(b"\x01\x28" if c[0] in(0x14,0x15) else b"\x94" if c[0]==0x19 else b"\x01"))
            else: out+=ok
        return out
class Kenwood:
    model=2031
    def __init__(s): s.b=b""; s.log=[]; s.tx=0; s.v={"ID":"021","FA":"00014074000","FB":"00014074000","MD":"2","DA":"1","PS":"1","AI":"0","FR":"0","FT":"0","FW":"0500","PC":"025","SM":"00010","FV":"1.04","TY":"000","AN":"100","KS":"020","FL":"1","SH":"30","SL":"04"}
    def feed(s,d):
        s.b+=d; out=""
        while b";" in s.b:
            x,s.b=s.b.split(b";",1); c=x.decode(errors="replace").strip()
            if c[:2] in("TX","RX"): s.tx=c[:2]=="TX"; s.log.append(c+";"); continue
            if c=="IF": out+="IF%s     +000000000%d%s0000000;"%(s.v["FA"],s.tx,s.v["MD"]); continue
            if len(c)==2 and c in s.v: out+=c+s.v[c]+";"
            elif c in("SM0",): out+="SM00010;"
            elif c[:2] in s.v and len(c)>2: s.v[c[:2]]=c[2:]
            elif c[:2]=="EX": out+=c[:9]+"0;"
            elif c[:3] in("AG0","SQ0"): out+=c[:3]+"100;"
            elif c=="PL": out+="PL050050;"
            elif c[:2] in("RG","MG","ML"): out+=c[:2]+"100;"
            elif c[:2] in("RL","PT","GT"): out+=c[:2]+"05;"
            elif c[:2] in("PA","RA"): out+=c[:2]+("00;" if c[:2]=="PA" else "0000;")
            elif len(c)<=3: out+=c[:2]+"0;"
        return out.encode()
def net(sim):
    srv=socket.create_server(("127.0.0.1",0))
    def talk(c):
        try:
            while d:=c.recv(4096):
                r=sim.feed(d)
                if r: c.sendall(r)
        except OSError: pass
    def run():
        while True: threading.Thread(target=talk,args=(srv.accept()[0],),daemon=True).start()
    threading.Thread(target=run,daemon=True).start(); return "127.0.0.1:%d"%srv.getsockname()[1]
def port(sim):
    if os.name=="nt": return net(sim)
    import pty, tty
    a,b=pty.openpty(); tty.setraw(a); tty.setraw(b)
    def run():
        try:
            while True:
                r=sim.feed(os.read(a,4096))
                if r: os.write(a,r)
        except OSError: pass
    threading.Thread(target=run,daemon=True).start(); return os.ttyname(b)
