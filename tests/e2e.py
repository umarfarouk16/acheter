"""Starts all five services on test ports and checks checkout, payments, access and sync.

Run: python tests/e2e.py   (uses each service's own .venv when it has one)
With TEST_MYSQL=1 every service uses the MySQL of tests/compose.mysql.yml instead of SQLite.
"""
import os,sys,json,socket,subprocess,time,sqlite3,tempfile,requests,threading,http.server,datetime
R=os.path.dirname(os.path.dirname(os.path.abspath(__file__))); D=tempfile.mkdtemp()
def python(service):
    venv=f'{R}/acheter-{service}/.venv/bin/python'
    return venv if os.path.exists(venv) else sys.executable
for k in ('SERVICE_API_KEY','PAYMENTS_API_KEY','ADMIN_PASSWORD','MYSQL_HOST','S3_BUCKET'): os.environ.pop(k,None)
base=dict(os.environ,PAYMENTS_API_KEY='k'*32,SERVICE_API_KEY='s'*32,STORE_SERVICE_URL='http://127.0.0.1:15111',ADMIN_PASSWORD='s3cret-admin',PYTHONDONTWRITEBYTECODE='1')
# Nothing listens on port 1. Without this, a test store would send its data to a shop running on the usual ports.
base.update({k+'_SERVICE_URL':'http://127.0.0.1:1' for k in ('NOTIFICATION','WAREHOUSE','ORDERS','PAYMENTS')})
P0=dict(store=15111,notify=15001,warehouse=15002,orders=15003,payments=15004)
procs={}; log=open(D+'/log','w')
MYSQL=os.getenv('TEST_MYSQL')=='1'
def mysql(**k):
    import pymysql
    return pymysql.connect(host='127.0.0.1',port=13306,user='root',password='root-test',autocommit=True,**k)
def myenv(n): return dict(MYSQL_HOST='127.0.0.1',MYSQL_PORT='13306',MYSQL_USER='checks_'+n,MYSQL_PASSWORD=n+'-Test-Passw0rd',MYSQL_DB='checks_'+n) if MYSQL else {}
if MYSQL: # fresh databases, made by the same release task that AWS runs
    c=mysql(); [c.cursor().execute(f'DROP DATABASE IF EXISTS checks_{n}') for n in P0]; c.close()
    logins={'DB_'+n.upper():json.dumps(dict(username='checks_'+n,password=n+'-Test-Passw0rd')) for n in P0}
    subprocess.run([python('store'),'release.py'],cwd=R+'/acheter-store',env=dict(base,MYSQL_HOST='127.0.0.1',MYSQL_PORT='13306',DB_ADMIN=json.dumps(dict(username='root',password='root-test')),**logins),check=True,timeout=120,stdout=log,stderr=log)
def start(n,extra={}):
    os.makedirs(f'{D}/{n}',exist_ok=True)
    procs[n]=subprocess.Popen([python(n),'-m','flask','--app','app','run','-p',str(P0[n])],cwd=f'{R}/acheter-{n}',env=dict(base,DATA_DIR=f'{D}/{n}',**myenv(n),**extra),stdout=log,stderr=log)
def wait(port):
    for _ in range(60):
        try: return requests.get(f'http://127.0.0.1:{port}/health',timeout=1)
        except Exception: time.sleep(.2)
    raise SystemExit(f'{port} down\n'+open(D+'/log').read()[-3000:])
fails=0
def ok(name,c,info=''):
    global fails; fails+=not c; print('PASS' if c else 'FAIL',name,info if not c else '')
ST='http://127.0.0.1:15111'; PY='http://127.0.0.1:15004'; H={'X-Service-Key':'k'*32}
yy=str(datetime.date.today().year+2)[-2:]
def card(n='4242 4242 4242 4242',e='12/'+yy,c='123'): return dict(number=n,expiry=e,cvc=c)
def order(card_=None,cart=None,**k): return requests.post(ST+'/store/order',json=dict(dict(name='T',email='t@example.com',cart=cart or [{'id':1,'qty':1}],card=card_ or card()),**k),timeout=30)
def db(n,q,*a):
    if MYSQL:
        c=mysql(db='checks_'+n); k=c.cursor(); k.execute(q.replace('?','%s'),a); r=list(k.fetchall()); c.close(); return r
    c=sqlite3.connect(f'{D}/{n}/'+{'store':'app','payments':'payments','orders':'orders','warehouse':'warehouse','notify':'notifications'}[n]+'.db'); r=c.execute(q,a).fetchall(); c.close(); return r
def counts(): return [db('warehouse','select count(*) from warehouse_orders')[0][0],db('notify','select count(*) from notifications')[0][0],db('orders','select count(*) from orders')[0][0]]
def restart_store(**x):
    if 'store' in procs: procs['store'].kill(); procs['store'].wait()
    start('store',dict(NOTIFICATION_SERVICE_URL='http://127.0.0.1:15001',WAREHOUSE_SERVICE_URL='http://127.0.0.1:15002',ORDERS_SERVICE_URL='http://127.0.0.1:15003',PAYMENTS_SERVICE_URL=PY,RATELIMIT_ENABLED='1',**x)); wait(15111)
try:
    start('notify');start('warehouse');start('orders');start('payments')
    for p in (15001,15002,15003,15004): wait(p)
    restart_store()
    c0=counts()
    r=order(); oid=r.json().get('order_id'); ok('approved order',r.status_code==200 and oid,r.text)
    ok('order confirmed',db('store','select status from orders where id=?',oid)==[('confirmed',)])
    ok('siblings notified once',counts()==[x+1 for x in c0],(c0,counts()))
    ok('amount from DB',db('payments','select amount_cents from payments')==[(99999,)])
    c1=counts()
    r=order(card('4000000000000002')); ok('declined 402',r.status_code==402 and r.json()['field']=='number',r.text)
    r=order(card('4000000000009995')); ok('insufficient 402',r.status_code==402 and 'insufficient' in r.text,r.text)
    n=db('store','select count(*) from orders')
    r=order(card('4111111111111111')); ok('non-test card 422',r.status_code==422,r.text)
    ok('invalid card leaves no order',n==db('store','select count(*) from orders'))
    ok('unpaid orders reach no sibling',counts()==c1)
    restart_store()
    r=order(card(e='01/20')); ok('expired 422',r.status_code==422 and r.json()['field']=='expiry',r.text)
    ok('negative qty rejected',order(cart=[{'id':1,'qty':-5}]).status_code==400)
    ok('string qty rejected',order(cart=[{'id':1,'qty':'1'}]).status_code==400)
    ok('over stock rejected',order(cart=[{'id':1,'qty':9999}]).status_code==400)
    r=order(cart=[{'id':3,'qty':1,'price':0.01},{'id':3,'qty':1}]); ok('tampered price ignored, dupes merged',r.status_code==200 and db('payments','select amount_cents from payments order by created_at desc limit 1')==[(69998,)],r.text)
    ok('sql injection email rejected/harmless',order(email="x' OR 1=1--").status_code==400)
    ok('rate limit 429 json',order().status_code==429)
    # direct service
    P=dict(idempotency_key='a'*32,order_id=77,amount_cents=500,card=card())
    ok('no key 401',requests.post(PY+'/payments',json=P).status_code==401)
    ok('wrong key 401',requests.post(PY+'/payments',json=P,headers={'X-Service-Key':'é'.encode()}).status_code==401)
    res=[]; ts=[threading.Thread(target=lambda:res.append(requests.post(PY+'/payments',json=P,headers=H))) for _ in range(10)]
    [t.start() for t in ts];[t.join() for t in ts]
    ok('10 concurrent same key -> 1 payment',all(x.status_code==200 for x in res) and len({x.json()['id'] for x in res})==1 and db('payments','select count(*) from payments where order_id=77')==[(1,)],[x.status_code for x in res])
    ok('key reuse other amount 409',requests.post(PY+'/payments',json=dict(P,amount_cents=1),headers=H).status_code==409)
    for a in (0,-5,1.5,True,'5',None): ok(f'bad amount {a!r}',requests.post(PY+'/payments',json=dict(P,idempotency_key='b'*32,amount_cents=a),headers=H).status_code==400)
    ok('dashboard needs login',requests.get(PY+'/').status_code==401)
    d=requests.get(PY+'/',auth=('admin','s3cret-admin')); ok('dashboard ok',d.status_code==200 and '4242' in d.text)
    raw=b''.join(open(f'{D}/{n}/{f}','rb').read() for n in ('store','payments') for f in os.listdir(f'{D}/{n}'))+repr([db('payments','select * from payments'),db('store','select * from orders')]).encode()
    ok('no card number stored or logged',not any(x in raw+open(D+'/log','rb').read() for x in (b'4242424242424242',b'4242 4242 4242 4242',b'4111111111111111',b'4000000000000002')))
    # admin
    a=requests.Session(); r=a.post(ST+'/login?next=//evil.example',data=dict(username='admin',password='s3cret-admin'),allow_redirects=False)
    ok('open redirect blocked','evil' not in r.headers['Location'],r.headers['Location']); ok('SameSite','SameSite=Lax' in r.headers['Set-Cookie'])
    r=a.get(ST+f'/orders/{oid}'); ok('order page shows payment','•••• 4242' in r.text and r.status_code==200)
    procs['payments'].kill();procs['payments'].wait()
    r=a.post(ST+f'/orders/{oid}/status',data=dict(status='cancelled')); ok('cancel blocked while refund impossible','refund failed' in r.text and db('store','select status from orders where id=?',oid)==[('confirmed',)])
    restart_store(); c1=counts()
    r=order(); ok('payments down -> 503, cancelled, not shipped',r.status_code==503 and 'not charged' in r.text and counts()==c1 and db('store','select status from orders order by id desc limit 1')==[('cancelled',)],r.text)
    # drops connection after receipt -> unknown
    class Q(http.server.BaseHTTPRequestHandler):
        def do_POST(s): s.rfile.read(int(s.headers['Content-Length'])); s.connection.close()
        def log_message(*a): pass
    h=http.server.HTTPServer(('127.0.0.1',15004),Q); threading.Thread(target=h.serve_forever).start()
    r=order(); ok('dropped connection -> pending hold',r.status_code==503 and 'on hold' in r.text and db('store','select status from orders order by id desc limit 1')==[('pending',)],r.text); h.shutdown();h.server_close()
    hold=db('store','select max(id) from orders')[0][0]
    start('payments'); wait(15004)
    a=requests.Session(); a.post(ST+'/login',data=dict(username='admin',password='s3cret-admin'))
    a.post(ST+f'/orders/{oid}/status',data=dict(status='cancelled')); ok('cancel refunds',db('payments','select status from payments where order_id=?',oid)==[('refunded',)] and db('store','select status from orders where id=?',oid)==[('cancelled',)])
    a.post(ST+f'/orders/{hold}/status',data=dict(status='cancelled')); ok('held order can be cancelled',db('store','select status from orders where id=?',hold)==[('cancelled',)])
    ok('seed order without payment page',a.get(ST+'/orders/2').status_code==200)

    # ── lock-down ──
    WH='http://127.0.0.1:15002'; OR='http://127.0.0.1:15003'; NO='http://127.0.0.1:15001'; K={'X-Service-Key':'s'*32}; A=('admin','s3cret-admin')
    for m,u in [('get',WH+'/'),('get',WH+'/warehouse/inventory'),('put',WH+'/warehouse/sync'),('post',WH+'/warehouse/inventory/ACH-001/adjust'),('post',WH+'/warehouse/orders/1/status'),('get',OR+'/'),('get',OR+'/orders'),('put',OR+'/orders/sync'),('get',NO+'/'),('post',NO+'/notify/order-confirmed'),('post',ST+'/internal/stock/ACH-001/adjust'),('post',ST+'/internal/orders/1/status')]:
        f=getattr(requests,m); x=[f(u,json={}).status_code,f(u,json={},headers={'X-Service-Key':'bad'}).status_code,f(u,json={},auth=('admin','wrong')).status_code]
        ok('locked '+u[21:],x==[401]*3,x)
    ok('payments key does not open others',requests.get(OR+'/orders',headers=H).status_code==401)
    ok('service key does not open payments',requests.post(PY+'/payments',json=P,headers=K).status_code==401)
    ok('health open',all(requests.get(u+'/health').status_code==200 for u in (WH,OR,NO,PY)))
    # CloudFront sends /static/ to the store's files, so a dashboard must not use it
    css=[(u,requests.get(u+'/',auth=A).text.split('rel="stylesheet" href="/')[-1].split('"')[0]) for u in (WH,OR,NO,PY)]
    ok('dashboard styles load from /assets',all(c.startswith('assets/') and requests.get(u+'/'+c).status_code==200 for u,c in css),css)
    ok('admin opens dashboards',all(requests.get(u+'/',auth=A).status_code==200 for u in (WH,OR,NO)))
    r=requests.post(WH+'/warehouse/inventory/ACH-001/adjust',data={'delta':1},auth=A,headers={'Origin':'http://evil.example'}); ok('cross-site form refused',r.status_code==403)
    # ── sync ──
    a=requests.Session(); a.post(ST+'/login',data=dict(username='admin',password='s3cret-admin'))
    st=lambda k:db('store','select stock from products where sku=?',k)[0][0]; wq=lambda k:db('warehouse','select quantity from inventory where sku=?',k)[0][0]
    so=lambda o:(db('store','select status from orders where id=?',o)+[(None,)])[0][0]; oo=lambda o:(db('orders','select status from orders where order_id=?',o)+[(None,)])[0][0]; wo=lambda o:(db('warehouse','select status from warehouse_orders where order_id=?',o)+[(None,)])[0][0]
    wid=lambda o:db('warehouse','select id from warehouse_orders where order_id=?',o)[0][0]
    allq=lambda:(dict(db('store','select sku,stock from products')),dict(db('warehouse','select sku,quantity from inventory')))
    restart_store(); x,y=allq(); ok('stock equal after start',x==y,(x,y))
    n=st('ACH-005'); r=order(cart=[{'id':5,'qty':2}]); o=r.json()['order_id']; ok('sale lowers stock in both',(st('ACH-005'),wq('ACH-005'))==(n-2,n-2))
    ok('all three confirmed',(so(o),oo(o),wo(o))==('confirmed','confirmed','received'),(so(o),oo(o),wo(o)))
    order(card('4000000000000002'),cart=[{'id':5,'qty':3}]); ok('declined returns stock',st('ACH-005')==n-2)
    order(card('4111111111111111'),cart=[{'id':5,'qty':3}]); ok('bad card returns stock',st('ACH-005')==n-2)
    adv=lambda o,s,**k:requests.post(WH+f'/warehouse/orders/{wid(o)}/status',json={'status':s},auth=A,**k)
    adv(o,'picking'); ok('picking -> processing',(so(o),oo(o),wo(o))==('processing','processing','picking'),(so(o),oo(o),wo(o)))
    adv(o,'packed'); a.post(ST+'/sync'); ok('packed survives a sync',(so(o),wo(o))==('processing','packed'))
    ok('early delete refused',(a.post(ST+f'/orders/{o}/delete'),so(o))[1]=='processing')
    a.post(ST+f'/orders/{o}/status',data={'status':'cancelled'}); ok('cancel everywhere',(so(o),oo(o),wo(o))==('cancelled',)*3); ok('cancel restocks both',(st('ACH-005'),wq('ACH-005'))==(n,n))
    a.post(ST+f'/orders/{o}/status',data={'status':'cancelled'}); a.post(ST+f'/orders/{o}/status',data={'status':'confirmed'}); ok('no double restock, no reopen',(st('ACH-005'),so(o))==(n,'cancelled'))
    ok('warehouse cannot revive cancelled',adv(o,'shipped').status_code==409 and wo(o)=='cancelled')
    a.post(ST+f'/orders/{o}/delete'); ok('cancelled order deletes',so(o) is None)
    o=order(cart=[{'id':5,'qty':1}]).json()['order_id']; adv(o,'shipped'); ok('shipped everywhere',(so(o),oo(o),wo(o))==('shipped',)*3)
    a.post(ST+f'/orders/{o}/status',data={'status':'delivered'}); ok('delivered',(so(o),oo(o),wo(o))==('delivered','delivered','shipped')); ok('warehouse cannot undo delivered',adv(o,'picking').status_code==409)
    a.post(ST+f'/orders/{o}/status',data={'status':'cancelled'}); ok('late cancel does not restock',st('ACH-005')==n-1)
    adj=lambda d:requests.post(WH+'/warehouse/inventory/ACH-004/adjust',json={'delta':d},auth=A); q=st('ACH-004')
    adj(10); ok('warehouse adjust reaches store',(st('ACH-004'),wq('ACH-004'))==(q+10,q+10)); ok('below zero refused',adj(-9999).status_code==409 and st('ACH-004')==q+10); ok('bad delta 400',adj('x').status_code==400)
    p=dict(name='iPad Pro 11" M4',price='799.99',stock='7',category_id='4',sku='ACH-004'); a.post(ST+'/products/4/edit',data=p); ok('admin stock edit reaches warehouse',wq('ACH-004')==7,wq('ACH-004'))
    restart_store(); a.post(ST+'/products/4/edit',data=dict(p,stock='1')); res=[]
    ts=[threading.Thread(target=lambda i=i:res.append(order(cart=[{'id':4,'qty':1}],email=f'b{i}@example.com').status_code)) for i in range(5)]; [t.start() for t in ts];[t.join() for t in ts]
    ok('last item sold once',sorted(res)==[200,400,400,400,400] or sorted(res).count(200)==1 and all(c in (200,400,409) for c in res),res); ok('stock is 0 in both',(st('ACH-004'),wq('ACH-004'))==(0,0))
    c=str(db('store','select id from customers limit 1')[0][0]); b=db('store','select count(*) from orders')[0][0]
    a.post(ST+'/orders/new',data={'customer_id':c,'product_id[]':'6','quantity[]':'-3','unit_price[]':'5'}); a.post(ST+'/orders/new',data={'customer_id':c,'product_id[]':'4','quantity[]':'1','unit_price[]':'5'}); ok('bad admin orders refused',db('store','select count(*) from orders')[0][0]==b)
    q=st('ACH-006'); a.post(ST+'/orders/new',data={'customer_id':c,'product_id[]':'6','quantity[]':'2','unit_price[]':'5'}); ok('admin order takes stock',(st('ACH-006'),wq('ACH-006'))==(q-2,q-2))
    # ── shop and admin rules ──
    restart_store(); a=requests.Session(); login=lambda s,u,p:s.post(ST+'/login',data=dict(username=u,password=p),allow_redirects=False)
    login(a,'admin','s3cret-admin'); post=lambda path,**d:a.post(ST+path,data=d,allow_redirects=False)
    n=db('store','select count(*) from orders'); v=st('ACH-003'); c0=db('store','select count(*) from customers')
    r=order(cart=[{'id':3,'qty':1}],total=100.0); ok('old price is not charged',r.status_code==409 and r.json()['prices']=={'3':349.99} and (n,v,c0)==(db('store','select count(*) from orders'),st('ACH-003'),db('store','select count(*) from customers')),r.text)
    for t in ('349.99',True,None,float('inf')): ok(f'bad total {t!r} refused',requests.post(ST+'/store/order',data=json.dumps(dict(name='T',email='t@example.com',cart=[{'id':3,'qty':1}],card=card(),total=t)),headers={'Content-Type':'application/json'}).status_code in (409,429))
    restart_store(); r=order(cart=[{'id':3,'qty':1}],total=349.99,name='First Buyer',email='same@example.com',phone='111',address='1 First St'); o1=r.json().get('order_id'); ok('shown total is charged',r.status_code==200 and db('payments','select amount_cents from payments where order_id=?',o1)==[(34999,)],r.text)
    r=order(cart=[{'id':6,'qty':1}],name='Second Buyer',email='same@example.com',phone='222',address='2 Second St'); o2=r.json().get('order_id')
    ok('an order cannot change a customer',db('store','select name,phone,address from customers where email=?','same@example.com')==[('First Buyer','111','1 First St')])
    t1,t2=(a.get(ST+f'/orders/{o}').text for o in (o1,o2)); ok('each order keeps its own address','1 First St' in t1 and '2 Second St' in t2 and '222' in t2 and '1 First St' not in t2)
    ok('other services get the name on the order',db('orders','select customer_name from orders where order_id=?',o2)==[('Second Buyer',)] and db('notify','select customer_name from notifications where order_id=?',o2)==[('Second Buyer',)] and 'Second Buyer' in a.get(ST+'/orders').text)
    res=[]; ts=[threading.Thread(target=lambda:res.append(order(cart=[{'id':8,'qty':1}],email='twice@example.com').status_code)) for _ in range(3)]; [t.start() for t in ts];[t.join() for t in ts]; ok('new customer ordering three times at once',res==[200]*3,res)
    P=dict(name='Test Lamp',price='10',stock='5',category_id='1',sku='LAMP-1'); r=post('/products/new',**P); lamp=(db('store','select id from products where sku=?','LAMP-1')+[(0,)])[0][0]; ok('product is created',r.status_code==302 and lamp)
    bad=[dict(P),dict(P,sku='L2',price='abc'),dict(P,sku='L2',price='nan'),dict(P,sku='L2',price='-5'),dict(P,sku='L2',stock='-5'),dict(P,sku='L2',stock='1.5'),dict(P,sku='L2',stock=''),dict(P,sku='L2',name=' '),dict(P,sku='L2',category_id='999')]
    x=[post('/products/new',**b) for b in bad]; ok('bad products are explained, and typed text is kept',all(r.status_code==400 and 'Product not saved' in r.text and 'LAMP-1' in r.text+b['sku'].replace('L2','LAMP-1') for r,b in zip(x,bad)) and 'value="Test Lamp"' in x[0].text and 'New Product' in x[0].text,[r.status_code for r in x])
    r=post(f'/products/{lamp}/edit',**dict(P,sku='ACH-001')); ok('edit cannot take another SKU',r.status_code==400 and 'Edit Product' in r.text); ok('edit can keep its own SKU',post(f'/products/{lamp}/edit',**dict(P,stock='6')).status_code==302 and st('LAMP-1')==6)
    C=dict(name='Ann',email='ann@example.com'); ok('customer is created',post('/customers/new',**C).status_code==302); ann=db('store','select id from customers where email=?','ann@example.com')[0][0]
    x=[post('/customers/new',**d) for d in (C,dict(C,email='nope'),dict(C,email='b@example.com',name=''))]; ok('bad customers are explained',all(r.status_code==400 and 'Customer not saved' in r.text for r in x),[r.status_code for r in x]); ok('customer edit',post(f'/customers/{ann}/edit',**dict(C,name='Ann B')).status_code==302 and post(f'/customers/{ann}/edit',**dict(C,email='same@example.com')).status_code==400)
    post('/documents/new',title='Lamp doc',doc_type='note',product_id=lamp); post('/documents/new',title='Order doc',doc_type='note',order_id=o2)
    post('/products/3/delete'); ok('sold product stays',db('store','select count(*) from products where id=3')==[(1,)] and 'Sony' in a.get(ST+f'/orders/{o1}').text)
    post(f'/products/{lamp}/delete'); ok('unsold product is deleted, its document stays',db('store','select count(*) from products where id=?',lamp)==[(0,)] and db('store','select product_id from documents where title=?','Lamp doc')==[(None,)])
    cust=db('store','select id from customers where email=?','same@example.com')[0][0]; post(f'/customers/{cust}/delete'); ok('customer with orders stays',a.get(ST+f'/orders/{o1}').status_code==200 and db('store','select count(*) from customers where id=?',cust)==[(1,)])
    post(f'/customers/{ann}/delete'); ok('customer without orders is deleted',db('store','select count(*) from customers where id=?',ann)==[(0,)])
    post(f'/orders/{o2}/status',status='cancelled'); r=post(f'/orders/{o2}/delete'); ok('order with a document deletes, document stays',r.status_code==302 and so(o2) is None and db('store','select order_id from documents where title=?','Order doc')==[(None,)] and db('store','select count(*) from order_contacts where order_id=?',o2)==[(0,)])
    sql=lambda q:a.post(ST+'/api/sql',json={'sql':q}).json(); n=db('store','select count(*) from documents'); r=sql('WITH x AS (SELECT 1) DELETE FROM documents'); ok('SQL console cannot change data','error' in r and db('store','select count(*) from documents')==n,r); r=sql('SELECT id FROM products'); ok('SQL console still reads',len(r.get('rows',[]))>=8,r)
    x={a.get(ST+'/customers').status_code for _ in range(130)}; ok('staff are not locked out by page views',x=={200},x)
    s=requests.Session(); ok('accented login is a normal failure',login(s,'é','ü').status_code==200); x=[login(s,'admin',f'wrong{i}').status_code for i in range(12)]; ok('password guessing stops at 10',x==[200]*9+[429]*3,x)
    restart_store(); x=[login(requests.Session(),'admin','s3cret-admin').status_code for _ in range(15)]; ok('correct logins are not counted',x==[302]*15,x)
    # each service with the exact command of its Dockerfile, while the 6 spare connections of a browser sit idle
    def idle(n):
        text=open(f'{R}/acheter-{n}/Dockerfile').read(); cmd=json.loads(text[text.rindex('CMD [')+4:].replace('\\\n','')); port=P0[n]+50; cmd[cmd.index('--bind')+1]=f'127.0.0.1:{port}'
        d=tempfile.mkdtemp(); g=subprocess.Popen([python(n),'-m',*cmd],cwd=f'{R}/acheter-{n}',env=dict(base,DATA_DIR=d,**myenv(n)),stdout=log,stderr=log); held=[]
        try:
            wait(port); held=[socket.create_connection(('127.0.0.1',port)) for _ in range(6)]; time.sleep(.5)
            try: return all(requests.get(f'http://127.0.0.1:{port}/health',timeout=3).status_code==200 for _ in range(3))
            except requests.RequestException: return False
        finally: [h.close() for h in held]; g.terminate(); g.wait()
    for n_ in P0: ok(f'{n_} answers while 6 connections are idle',idle(n_))
    # outage: services catch up on the next change
    procs['warehouse'].kill();procs['warehouse'].wait();procs['orders'].kill();procs['orders'].wait(); restart_store(); a.cookies.clear(); a.post(ST+'/login',data=dict(username='admin',password='s3cret-admin'))
    o=order(cart=[{'id':6,'qty':1}]).json().get('order_id'); ok('checkout works with siblings down',so(o)=='confirmed'); r=a.post(ST+'/sync'); ok('admin told about outage','Could not reach' in r.text)
    start('warehouse');start('orders');wait(15002);wait(15003); a.post(ST+'/sync'); x,y=allq(); ok('outage healed',(oo(o),wo(o))==('confirmed','received') and x==y)
    old={'version':1,'orders':[],'inventory':[]}; r=requests.put(WH+'/warehouse/sync',json=old,headers=K); ok('stale sync ignored',r.json()['status']=='ignored' and allq()[1]==x)
    r=requests.put(WH+'/warehouse/sync',json={'version':10**18,'orders':[{}],'inventory':[]},headers=K); ok('malformed sync changes nothing',r.status_code==400 and allq()[1]==x)
    procs['store'].kill();procs['store'].wait(); r=adj(1); ok('store down: warehouse changes nothing',r.status_code==503 and allq()[1]==x)
    for n_ in ('store','notify','orders','warehouse'):
        p=subprocess.run([python(n_),'-c','import app'],cwd=f'{R}/acheter-{n_}',env=dict(os.environ,FLASK_ENV='production',DATA_DIR=D,PYTHONDONTWRITEBYTECODE='1'),capture_output=True,text=True,timeout=20); ok(f'{n_} prod refuses default secrets',p.returncode!=0 and 'before running in production' in p.stderr,p.stderr[-300:])
    # production guard
    p=subprocess.run([python('payments'),'app.py'],cwd=R+'/acheter-payments',env=dict(os.environ,FLASK_ENV='production',DATA_DIR=D,PYTHONDONTWRITEBYTECODE='1'),capture_output=True,text=True,timeout=20); ok('prod refuses default secrets',p.returncode!=0 and 'PAYMENTS_API_KEY' in p.stderr)
    print('fails',fails)
    if '--serve' in sys.argv: restart_store(); print('serving',flush=True); time.sleep(100000)
finally:
    [p.kill() for p in procs.values()]
sys.exit(1 if fails else 0)
if fails: print(open(D+'/log').read()[-3000:])
