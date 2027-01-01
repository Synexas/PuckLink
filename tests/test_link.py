import sys,time,threading,queue,socket,struct,json
sys.path.insert(0, str(__import__('pathlib').Path(__file__).resolve().parent.parent / 'app'))
import link as L
class Net:  # virtual internet: hosts behind port-restricted NATs
    def __init__(s): s.pub={};s.lan={}
class Sock:
    def __init__(s,net,lan,pub,sym=False,netid=0):
        s.n=net;s.a=(lan,5000+len(net.lan));s.pub=pub;s.sym=sym;s.netid=netid;s.q=queue.Queue();s.map={};s.ok=set();net.lan[(netid,s.a)]=s;s.np=40000+len(net.lan)*100;s.up=True
    def settimeout(s,t):s.t=t
    def getsockname(s):return s.a
    def close(s):s.up=False
    def recvfrom(s,n):
        try:return s.q.get(timeout=.2)
        except queue.Empty:raise socket.timeout()
    def sendto(s,d,to):
        assert len(d)<1300,len(d)
        if not s.up:return
        if to[0]==STUNIP:
            src=s.out(to);x=struct.pack('>BBHI',0,1,src[1]^(L.COOKIE>>16),struct.unpack('>I',socket.inet_aton(src[0]))[0]^L.COOKIE)
            s.q.put((b'\x01\x01'+struct.pack('>H',12)+d[4:20]+struct.pack('>HH',0x20,8)+x,to));return
        t=s.n.lan.get((s.netid,to))
        if t: t.q.put((d,s.a));return
        if to[0].startswith('192.168'):return
        src=s.out(to);t=s.n.pub.get(to)
        if t and (src in t.ok) and t.up:t.q.put((d,src))
    def out(s,to):
        k=to if s.sym else 0
        if k not in s.map:s.np+=1;s.map[k]=(s.pub,s.np);s.n.pub[s.map[k]]=s
        s.ok.add(to);return s.map[k]
STUNIP='9.9.9.9'
class Board:
    log=[]
    def publish(s,t):Board.log.append((time.time(),t))
    def listen(s):
        i=max(0,len(Board.log)-3)
        while 1:
            while i<len(Board.log):yield Board.log[i][1];i+=1
            time.sleep(.05)
def pair(symL=False,symP=False,same=False,codeP=None):
    Board.log=[];n=Net();code=L.new_code();got=[]
    a=Sock(n,'192.168.1.5','1.1.1.1',symL,0);b=Sock(n,'192.168.1.5' if not same else '192.168.1.9','2.2.2.2',symP,0 if same else 1)
    st=[(STUNIP,1)]
    p=L.Link('pc',codeP or code,got.append,b,Board(),lambda:[b.a[0]],st);time.sleep(.2)
    l=L.Link('laptop',code.lower().replace('-',' '),None,a,Board(),lambda:[a.a[0]],st)
    return n,l,p,got,code
def wait(f,t):
    e=time.time()+t
    while time.time()<e:
        if f():return True
        time.sleep(.05)
    return False
t=time.time();n,l,p,got,c=pair();assert wait(lambda:l.connected and p.connected,10),(l.describe(),p.describe());print('different NATs',round(time.time()-t,1),'s',l.peer)
msgs=[b'/tracking/trackers/1/position\0\0\0,fff\0\0\0\0'+b'x'*12]*18+[b'/evil\0\0\0'];l.send_frame(msgs)
assert wait(lambda:got,2);assert L.split_frame(got[0])==msgs[:18]
# replay & junk
b=p.sock;box=L.seal(l.session,b'L'+struct.pack('>Q',1),b'f');k=len(got);b.q.put((box,('6.6.6.6',1)));b.q.put((b'junk'*20,('6.6.6.6',1)));time.sleep(.4);assert len(got)==k and p.peer[0]=='1.1.1.1'
# laptop restarts
l.close();time.sleep(.3);l2=L.Link('laptop',c,None,Sock(n,'192.168.1.7','1.1.1.1',False,0),Board(),lambda:['192.168.1.7'],[(STUNIP,1)])
assert wait(lambda:l2.connected and p.connected and p.peer==l2.sock.map[0],10),p.describe();l2.send_frame(msgs);assert wait(lambda:len(got)>k,2);print('laptop restart ok')
# pc restarts
p.close();p.sock.close();g2=[];time.sleep(.2);p2=L.Link('pc',c,g2.append,Sock(n,'192.168.1.5','2.2.2.2',False,1),Board(),lambda:['192.168.1.5'],[(STUNIP,1)])
assert wait(lambda:p2.connected and l2.connected and l2.peer in p2.sock.map.values(),30),(l2.describe(),p2.describe());print('pc restart ok')
n,l,p,g,c=pair(same=True);assert wait(lambda:l.connected and p.connected,8);print('same LAN',l.peer)
n,l,p,g,c=pair(symL=True,symP=True);n2,l3,p3,g3,c3=0,*[None]*4
print('both strict: waiting');assert not wait(lambda:l.connected,17);print(l.describe())
n,l,p,g,c=pair(codeP=L.new_code());assert not wait(lambda:l.connected,17);print(l.describe());print('LINK OK')
