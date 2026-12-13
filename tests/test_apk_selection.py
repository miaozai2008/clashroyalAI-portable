"""Root CMD entry points with a simulated installed package and no device I/O."""
from contextlib import contextmanager
from types import SimpleNamespace
import sys

import pytest
import preflight
import run
from native_channel import training
from portable_config import load_config


def install_fixture(monkeypatch, digest):
    def query(cfg, *args):
        if args == ('connect',cfg.serial):
            return 'connected'
        if args == ('shell','pm','path',cfg.profile['package']):
            return 'package:/data/app/~~a-B==/nullsroyale.rel.free-xy_=/base.apk'
        if args == ('shell','sha256sum','/data/app/~~a-B==/nullsroyale.rel.free-xy_=/base.apk'):
            return digest
        pytest.fail(f'Unexpected device operation {args}')
    monkeypatch.setattr(preflight,'adb',query)


@pytest.mark.parametrize('device_check',[True,False])
def test_root_independent_routing(monkeypatch, device_check):
    cfg=load_config()
    monkeypatch.setattr(sys,'argv',['run.py']+(['--check-device'] if device_check else ['--play','--native-input']))
    calls=[]
    monkeypatch.setattr(training,'check_files',lambda cfg,**kw:calls.append(('files',kw)))
    monkeypatch.setattr(training,'run',lambda cfg,build,execute,limit,seconds,**kw:calls.append(('play',execute,limit)))
    @contextmanager
    def handshake(cfg,build,execute,stopped):
        calls.append(('handshake',execute))
        yield SimpleNamespace(pid=123)
    monkeypatch.setattr(training,'connection',handshake)
    monkeypatch.setattr(training,'get_config',lambda:SimpleNamespace(
        raw={'device':{'lock_port':0}},serial='test',root=cfg.root,profile=cfg.profile))
    run.main()
    assert calls==[('files',dict(load_model=device_check)),
                   ('handshake',False) if device_check else ('play',True,0)]


def test_root_independent_preserves_once(monkeypatch):
    calls=[]
    monkeypatch.setattr(sys,'argv',['run.py','--play','--native-input','--once'])
    monkeypatch.setattr(training,'main',lambda argv:calls.append(argv))
    assert run.main()==0 and calls==[['--play','--once']]


@pytest.mark.parametrize('digest',['','123','0'*64,
    'da7b6cfe28b60fac744bbb3997de6adbd0cab51b5f4d9a06ff25502f18adec39'])
def test_other_packages_fail_before_forwarding(monkeypatch,digest):
    from native_channel import link
    cfg=load_config()
    install_fixture(monkeypatch,digest)
    monkeypatch.setattr(link,'check_artifacts',lambda *_:dict(apk=cfg.profile['prepared_apk_sha256']))
    monkeypatch.setattr(link,'check_reader_device',lambda *a,**kw:123)
    def no_forward(cfg,*args):
        assert args==('shell','pm list packages com.android.vending')
        return ''
    monkeypatch.setattr(link,'adb',no_forward)
    with pytest.raises((RuntimeError,ValueError), match='Stopped'):
        with link.connection(cfg,cfg.root/'game',True,lambda:False):
            pytest.fail('Unexpected connection')
