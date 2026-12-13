"""Compile the pinned extension or rebuild the verified single-DEX APK offline."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path[:0] = [str(ROOT / 'app')]
from portable_config import load_config, sha256
from hero_registry import REGISTRY_SHA256
# The signed DEX expects this filename. Its content is liblocalplay.so.
LOADER_SLOT = 'lib/arm64-v8a/libroyalebot.so'
LEGACY_BASE = 'lib/arm64-v8a/libroyalebot_base.so'
ENGINE = 'lib/arm64-v8a/libg.so'
ENGINE_SHA = '0b580222e5a3502cf153bb5e6297ec32d2b154b605b777c74873dd75722e4eaa'
UPSTREAM_SHA = '52bbc41d66a44e3e64cfeb1b9793c7f31f5c2a09e4909b74809afef7a0eeccf5'
SIGNER = '149602b4ad5e17912630235d7cf8f44215fdd2b2399b8981abf95df51a72c8a1'


def signature_entry(name):
    upper = name.upper()
    if not upper.startswith("META-INF/") or "/" in upper[9:]:
        return False
    leaf = upper[9:]
    return (leaf == "MANIFEST.MF" or leaf.startswith("SIG-")
            or leaf.endswith((".SF", ".RSA", ".DSA", ".EC")))


def digest_entry(archive, name):
    with archive.open(name) as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def certificates(java, signer, apk):
    result = subprocess.run([str(java), '-Duser.language=en', '-Duser.country=US',
                             '-jar', str(signer), 'verify', '--print-certs', str(apk)],
                            capture_output=True, text=True, encoding='utf-8', errors='replace', check=True)
    values = re.findall(r'(?m)^(?:Signer #\d+|V[0-9.]+ Signer):? certificate SHA-256 digest: ([0-9a-fA-F]+)\s*$', result.stdout)
    if not values:
        raise ValueError('No verified APK signing certificate')
    return sorted({v.lower() for v in values})


def write_headers(upstream, engine, work):
    # Pinned ClashMaster game step callback support only. No observer, offline
    # engine, command server, or player telemetry from upstream is linked.
    if sha256(upstream) != UPSTREAM_SHA or hashlib.sha256(engine).hexdigest() != ENGINE_SHA:
        raise ValueError('Unrecognized game or ClashMaster source')
    src = upstream.read_text(encoding='utf-8')
    helpers = src[src.index('void emit_absolute_jump('):src.index('bool process_uses_ndk_translation() {')]
    installer = src[src.rindex('bool install_inline_hook('):src.index('bool install_hooks(std::uintptr_t libg_base) {')]
    (work / 'game_step.inc').write_text(
        '// ClashMaster, Copyright (c) 2026 Raj Kashyap. MIT, docs/ClashMaster-LICENSE.txt\n'
        + helpers + installer, encoding='utf-8')
    ph = struct.unpack_from('<Q', engine, 32)[0]
    size, count = struct.unpack_from('<HH', engine, 54)
    segments = [struct.unpack_from('<IIQQQQQQ', engine, ph + i*size) for i in range(count)]

    def fingerprint(address):
        for kind, flags, offset, start, _, length, *_ in segments:
            if kind == 1 and flags & 1 and start <= address <= start + length - 16:
                pos = offset + address - start
                return '{' + ','.join(map(str, engine[pos:pos+16])) + '}'
        raise ValueError('Missing game callback')
    full, alternate = 0xd9bba0, 0xd9cc24
    checks = [full, alternate, 0xd9c598, 0xe55ea4, 0xe57d94, 0xf671a0, 0x198db50, 0x198db60,
              0x109b73c, 0x878c00, 0xe56684, 0xe5640c]
    lines = [f'#define ENGINE_SHA "{ENGINE_SHA}"', f'constexpr uintptr_t full_offset={full}, alt_offset={alternate};',
             f'constexpr uint8_t full_start[16]={fingerprint(full)}, alt_start[16]={fingerprint(alternate)};',
             'static bool verified_engine() {',
             'static const struct {uintptr_t address; uint8_t signature[16];} sites[]={']
    lines.extend('{' + str(addr) + ',' + fingerprint(addr) + '},' for addr in checks)
    lines += ['}; uint8_t actual[16]; for(const auto &s:sites) {',
              'if(!rd(base+s.address,actual,16)) { LOGE("engine field unreadable %td",&s-sites); return false; }',
              'if(memcmp(actual,s.signature,16)) { LOGE("engine signature mismatch %td",&s-sites); return false; }',
              '} return true; }']
    (work / 'identity.inc').write_text('\n'.join(lines), encoding='ascii')


def check_launcher(archive):
    names = archive.namelist()
    if (len(names) != len(set(names)) or LEGACY_BASE in names or LOADER_SLOT not in names
            or [n for n in names if n.endswith('.dex')] != ['classes.dex']):
        raise ValueError('Expected the verified independent single-DEX APK')
    return digest_entry(archive, 'classes.dex')


def rewrite(source, target, library, expected_library):
    # Keep the loader's existing filename. Its contents are entirely new.
    check_launcher(source)
    if digest_entry(source, LOADER_SLOT) != expected_library:
        raise ValueError('Expected the verified independent APK')
    if not library or b'libroyalebot' in library:
        raise ValueError('Unexpected legacy dependency')
    expected = {}
    with zipfile.ZipFile(target, 'x', allowZip64=True) as dest:
        for item in source.infolist():
            if signature_entry(item.filename):
                continue
            data = library if item.filename == LOADER_SLOT else source.read(item)
            expected[item.filename] = hashlib.sha256(data).hexdigest()
            dest.writestr(item, data)
    return expected


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--clashmaster', type=Path, default=ROOT.parent / 'ClashMaster')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--engine-apk', type=Path, help='compile only, read the pinned engine from a local original APK')
    mode.add_argument('--sign-local', action='store_true', help='create a separate APK with the existing local signer')
    parser.add_argument('--out', type=Path, default=ROOT/'build/localplay')
    args = parser.parse_args()
    cfg = load_config()
    def tool(name):
        return ROOT / os.path.expandvars(cfg.raw['build'][name])
    ndk = tool('ndk') / 'toolchains/llvm/prebuilt/windows-x86_64/bin'
    baseline = args.engine_apk or ROOT / cfg.profile['prepared_apk']
    if (cfg.profile['engine_sha256'] != ENGINE_SHA or
            (not args.engine_apk and sha256(baseline) != cfg.profile['prepared_apk_sha256'])):
        raise ValueError('Baseline mismatch')
    subprocess.run([sys.executable, '-B', ROOT/'tools/generate_hero_registry.py', '--check'], check=True)
    out = args.out.resolve()
    if not out.is_relative_to((ROOT/'build').resolve()):
        raise ValueError('Keep experimental builds under build/')
    out.mkdir(parents=True, exist_ok=True)
    apk = out/'training.apk'
    if args.sign_local and (apk.exists() or apk.with_suffix('.json').exists()):
        raise ValueError('Use a new --out directory to preserve previous builds')
    with tempfile.TemporaryDirectory(dir=out) as temp:
        work = Path(temp)
        with zipfile.ZipFile(baseline) as archive:
            if not args.engine_apk:
                launcher = check_launcher(archive)
            write_headers(args.clashmaster/'native_runner/probe/cr_replay_probe.cpp', archive.read(ENGINE), work)
        library = work/'liblocalplay.so'
        subprocess.run([ndk/'clang++.exe', '--target=aarch64-linux-android31', '-std=c++17',
            '-fPIC', '-shared', '-O2', '-Wall', '-Wextra', '-Werror', '-fvisibility=hidden',
            '-fno-exceptions', '-fno-rtti', '-nostdlib++', '-mno-outline-atomics', '-Wl,-z,defs',
            '-Wl,-z,max-page-size=16384', '-Wl,-soname,liblocalplay.so', '-s',
            '-Wl,--version-script='+str(HERE/'localplay.exports'), '-I'+str(work),
            HERE/'extension.cpp','-llog','-o',library], check=True)
        info = subprocess.check_output([ndk/'llvm-readelf.exe','-d','--dyn-syms', library], text=True)
        needed = [line.split('[')[-1].rstrip(']') for line in info.splitlines() if '(NEEDED)' in line]
        exports = [x.split()[-1] for x in info.splitlines() if 'GLOBAL' in x and ' UND ' not in x]
        if exports != ['JNI_OnLoad'] or not set(needed) <= {'libc.so','libm.so','libdl.so','liblog.so'}:
            raise ValueError((exports, needed))
        binary = library.read_bytes()
        digest = hashlib.sha256(binary).hexdigest()
        print('Independent ARM64 library', digest, needed, flush=True)
        (out/('liblocalplay-'+digest[:12]+'.so')).write_bytes(binary)
        if not args.sign_local:
            return
        java = tool('java')
        signer, align = tool('build_tools')/'lib/apksigner.jar', tool('build_tools')/'zipalign.exe'
        if certificates(java, signer, baseline) != [SIGNER]:
            raise ValueError('Unexpected baseline signer')
        unsigned, aligned, signed = (work/name for name in ('unsigned.apk','aligned.apk','signed.apk'))
        with zipfile.ZipFile(baseline) as archive:
            expected = rewrite(archive, unsigned, binary, cfg.profile['native_library_sha256'])
        subprocess.run([align, '-P','16','-f','4',unsigned,aligned], check=True)
        signing = ROOT/'private/signing'
        subprocess.run([java,'-jar',signer,'sign','--ks', signing/'reviewfix-local.p12',
                        '--ks-key-alias','royalebot','--ks-pass','file:'+str(signing/'reviewfix-local.password'),
                        '--out',signed,aligned], check=True, capture_output=True)
        if certificates(java, signer, signed) != [SIGNER]:
            raise ValueError('Unexpected signer')
        subprocess.run([align,'-c','-P','16','4',signed], check=True, capture_output=True)
        with zipfile.ZipFile(signed) as archive:
            if check_launcher(archive) != launcher:
                raise ValueError('Launcher changed during packaging')
            actual = {n:digest_entry(archive,n) for n in archive.namelist() if not signature_entry(n)}
            if actual != expected or actual.get(LOADER_SLOT) != digest or LEGACY_BASE in actual:
                raise ValueError('Final payload mismatch')
        with signed.open('rb') as src, apk.open('xb') as dest:
            shutil.copyfileobj(src,dest)
        report = dict(schema='localplay/1', apk=sha256(apk), library=digest, engine=ENGINE_SHA,
                      registry=REGISTRY_SHA256, certificate=SIGNER, upstream=UPSTREAM_SHA,
                      launcher_sha256=launcher, unchanged=len(actual)-1, runtime_validated=False)
        apk.with_suffix('.json').write_text(json.dumps(report, indent=2)+'\n', encoding='utf-8')
        print(apk, report)


if __name__ == '__main__':
    main()
