import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
import browser_workspace as b

class Request:
    def __init__(self,url,method='GET',kind='document',navigation=True):
        self.url=url; self.method=method; self.resource_type=kind; self.nav=navigation
    def is_navigation_request(self): return self.nav
class Route:
    def __init__(self,request): self.request=request; self.fulfilled=None; self.aborted=False
    def fulfill(self,**kwargs): self.fulfilled=kwargs
    def abort(self,*args): self.aborted=True

class BrowserTests(unittest.TestCase):
    def test_public_url_canonical(self):
        self.assertEqual(b.validate_url('https://EXAMPLE.com:443'), 'https://example.com/')
        self.assertEqual(b.validate_url('http://example.com/a?q=z'),'http://example.com/a?q=z')
    def test_reject_unsafe_urls(self):
        for value in ('http://127.0.0.1','http://2130706433','http://0x7f000001','http://169.254.169.254','http://[::1]','file:///etc/passwd','javascript:alert(1)','https://foo.local','https://localhost','https://a.internal','https://example.com:8080','https://user:pw@example.com/','https://example.com/?api_key=secret','https://example.com/#fragment','https://example.com\\@localhost/', 'https://foo..com'):
            with self.subTest(value=value),self.assertRaises(ValueError): b.validate_url(value)
    def test_public_ip(self):
        for ip in ('127.0.0.1','169.254.169.254','10.0.0.1','192.168.0.1','100.64.0.1','0.0.0.0','::1','fe80::1','fd00::1','::ffff:8.8.8.8','224.0.0.1','ff02::1'):
            with self.subTest(ip=ip): self.assertFalse(b.public_ip(ip))
        self.assertTrue(b.public_ip('8.8.8.8'))
    @patch('browser_workspace.subprocess.run')
    def test_dns_mixed_denied(self,run):
        run.return_value.stdout='["8.8.8.8", "10.0.0.1"]'
        with self.assertRaises(PermissionError): b.resolve_public('example.com')
        run.return_value.stdout='["8.8.8.8"]'; self.assertEqual(b.resolve_public('example.com'),'8.8.8.8')
    def policy(self,ctype='text/html',body=b'hello'):
        self.calls=[]
        def fetch(url,ip,deadline,cap): self.calls.append((url,ip)); return 200,{'content-type':ctype},body
        return b.RoutePolicy('https://example.com/', '8.8.8.8',time.monotonic()+30,fetch)
    def test_exact_main_and_redirects(self):
        pol=self.policy(); r=Route(Request('https://example.com/')); pol(r); self.assertIsNotNone(r.fulfilled)
        for u in ('https://example.com/another','https://example.net/','https://example.com/'):
            r=Route(Request(u)); pol(r); self.assertTrue(r.aborted)
        self.assertEqual(len(self.calls),1)
    def test_unsafe_request_types(self):
        pol=self.policy('image/png');
        for r in (Route(Request('https://example.com/a','POST','image',False)),Route(Request('https://example.net/a','GET','image',False)),Route(Request('https://example.com/a','GET','script',False)),Route(Request('https://example.com/a','GET','xhr',False)),Route(Request('https://example.com/a','GET','document',False))):
            pol(r); self.assertTrue(r.aborted)
        self.assertEqual(self.calls,[])
        r=Route(Request('https://example.com/logo.png','GET','image',False)); pol(r); self.assertIsNotNone(r.fulfilled)
    def test_type_mismatch(self):
        pol=self.policy('application/octet-stream'); r=Route(Request('https://example.com/')); pol(r); self.assertTrue(r.aborted); self.assertIsNotNone(pol.main_error)
    def test_byte_and_request_caps(self):
        pol=self.policy('image/png'); pol.count=b.MAX_REQUESTS; r=Route(Request('https://example.com/logo.png','GET','image',False)); pol(r); self.assertTrue(r.aborted)
        pol.count=0; pol.total=b.MAX_TOTAL; r=Route(Request('https://example.com/logo.png','GET','image',False)); pol(r); self.assertTrue(r.aborted)
        self.assertEqual(self.calls,[])
    def test_bad_timeout(self):
        with self.assertRaises(ValueError): b.browse('https://example.com',timeout=31)
    def test_symlink_root(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); target=root/'target'; target.mkdir(); link=root/'link'; link.symlink_to(target)
            with self.assertRaises(PermissionError): b._private_root(link)
    @patch('browser_workspace.socket.create_connection')
    def test_connect_pin(self,connect):
        conn=b.PinnedHTTP('example.com',80,'8.8.8.8',2,False); conn.connect(); connect.assert_called_once_with(('8.8.8.8',80),2)

if __name__=='__main__': unittest.main()
