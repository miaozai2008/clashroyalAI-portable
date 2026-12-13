import hashlib
import json
from types import SimpleNamespace as S
from zipfile import ZipFile

import pytest
from native_channel import build as pack
from portable_config import load_config


def test_release_contains_only_the_verified_independent_library():
    cfg = load_config()
    with ZipFile(cfg.root/cfg.profile['prepared_apk']) as archive:
        assert archive.namelist().count(pack.LOADER_SLOT) == 1
        assert pack.LEGACY_BASE not in archive.namelist()
        assert pack.check_launcher(archive) == json.loads((cfg.root/'game/training.json').read_bytes())['launcher_sha256']
        assert b'ReviewManagerFactory' not in archive.read('classes.dex')
        binary = archive.read(pack.LOADER_SLOT)
        assert b'liblocalplay.so' in binary
        assert hashlib.sha256(binary).hexdigest() == cfg.profile['native_library_sha256']


def test_rebuild_preserves_other_files_and_rejects_wrong_baseline(tmp_path):
    original = tmp_path/'original.apk'
    output = tmp_path/'rebuilt.apk'
    with ZipFile(original,'w') as archive:
        archive.writestr(pack.LOADER_SLOT,b'baseline')
        archive.writestr('classes.dex',b'unchanged')
        archive.writestr('META-INF/CERT.SF',b'obsolete')
    with ZipFile(original) as archive:
        with pytest.raises(ValueError,match='verified independent'):
            pack.rewrite(archive,output,b'new','wrong')
        pack.rewrite(archive,output,b'new',hashlib.sha256(b'baseline').hexdigest())
    with ZipFile(output) as archive:
        assert archive.read(pack.LOADER_SLOT)==b'new'
        assert archive.read('classes.dex')==b'unchanged'
        assert 'META-INF/CERT.SF' not in archive.namelist()


@pytest.mark.parametrize('line', [
    'Signer #1 certificate SHA-256 digest: abcd',
    'V3.0 Signer: certificate SHA-256 digest: abcd',
    'V3.1 Signer: certificate SHA-256 digest: ABCD',
])
def test_signer_certificate_check_handles_current_and_legacy_android_tools(line, monkeypatch):
    monkeypatch.setattr(pack.subprocess, 'run', lambda *a, **kw: S(stdout=line+'\n'))
    assert pack.certificates('java', 'signer', 'apk') == ['abcd']



def test_release_record_cannot_override_pinned_package(tmp_path):
    from dataclasses import replace
    from native_channel.link import check_artifacts

    cfg = load_config()
    game = tmp_path/'game'
    game.mkdir()
    apk = game/'training.apk'
    apk.write_bytes(b'unverified')
    report = json.loads((cfg.root/'game/training.json').read_bytes())
    report['apk'] = hashlib.sha256(apk.read_bytes()).hexdigest()
    (game/'training.json').write_text(json.dumps(report))
    with pytest.raises(ValueError, match='identity mismatch'):
        check_artifacts(replace(cfg,root=tmp_path),game)


def test_old_review_dex_cannot_return_on_rebuild(tmp_path):
    apk = tmp_path/'old.apk'
    with ZipFile(apk,'w') as z:
        z.writestr('classes.dex',b'loader')
        z.writestr('classes2.dex',b'review')
        z.writestr(pack.LOADER_SLOT,b'baseline')
    with ZipFile(apk) as z, pytest.raises(ValueError,match='single-DEX'):
        pack.rewrite(z,tmp_path/'out.apk',b'new',hashlib.sha256(b'baseline').hexdigest())
    assert not (tmp_path/'out.apk').exists()
