"""Local, ordered, one-request-at-a-time transport for the independent training APK."""
from contextlib import contextmanager
import json
import re
import secrets
import socket
import struct
import time

from contracts import ActionKind
from hero_registry import HEROES, REGISTRY_SHA256
from portable_config import sha256
from preflight import adb, check_reader_device, installed_apk_hash
from tower_telemetry import player_mode

HELLO = struct.Struct('<8sQ')
CAPS = struct.Struct('<8sQ64s64sii')
REQUEST = struct.Struct('<QQQ10iI3i')
RESULT = struct.Struct('<4i')
REASONS = ('submitted','checked','bound','invalid_packet','wrong_battle','stale_tick',
           'wrong_owner','context_unavailable','hand_changed','form_changed','cost_changed',
           'insufficient_elixir','source_gone','controller_changed','not_ready','allocation_failed',
           'command_mismatch','client_rejected','expired','generation_changed')


def action_fields(plan, names):
    r = plan.request
    if plan.cost_milli % 1000:
        raise ValueError('Unexpected fractional cost')
    cost = plan.cost_milli // 1000
    if plan.action_kind == ActionKind.ACTIVATE_ABILITY:
        return (189, r['source_card_id'], cost, 0, 0, 0, 0, 0, r['source_entity'],
                r['controller_slot'], plan.charges_before)
    if plan.action_kind != ActionKind.PLAY_CARD:
        raise ValueError('Only card and ability requests can be transported')
    return (153, names.id_of(plan.card_name), cost, r['slot'], r['x'], r['y'],
            plan.hero_form_card_id or 0, plan.evolution.progress if plan.evolution else -1, 0, 0, 0)


class Link:
    def __init__(self, sock, pid, engine, execute, stopped):
        self.sock, self.stopped = sock, stopped
        self.pid = pid
        self.session = secrets.randbelow(0xffffffff) + 1
        self.execute = execute
        self.sequence = self.generation = 0
        self.battle = self.owner = None
        mode = b'CRACT001' if execute else b'CRCHK001'
        sock.settimeout(1)
        sock.sendall(HELLO.pack(mode, self.session))
        caps = CAPS.unpack(self.read(CAPS.size))
        if caps != (mode, self.session, engine.encode(), REGISTRY_SHA256.encode(), pid, len(HEROES)):
            raise ConnectionError('Independent extension identity or capabilities mismatch')

    def read(self, count):
        data = bytearray()
        end = time.monotonic()+1
        self.sock.settimeout(.025)
        while len(data) < count:
            if self.stopped() or time.monotonic() >= end:
                self.sock.close()
                raise ConnectionError('Channel stopped or timed out. Submission unknown, do not retry.')
            try:
                part = self.sock.recv(count - len(data))
            except socket.timeout:
                continue
            if not part:
                raise ConnectionError('Independent extension disconnected')
            data.extend(part)
        return data

    def exchange(self, frame, fields=None):
        if not player_mode(frame.meta.get('mode')):
            raise ConnectionError('Refusing to bind or submit outside player mode')
        battle = frame.meta['native_battle']
        owner = frame.meta['local_team']
        if type(owner) is not int or owner not in (0,1) or not re.fullmatch('[1-9a-f][0-9a-f]{0,15}', battle):
            raise ValueError('Invalid local battle identity')
        binding = fields is None
        if not binding and (not self.generation or (battle,owner)!=(self.battle,self.owner)):
            raise ConnectionError('Request does not belong to bound match')
        self.sequence += 1
        op, *body = (0,)*11 if binding else fields
        request = REQUEST.pack(self.session, self.sequence, int(battle,16), op, frame.tick, owner,
                               *body, 0 if binding else self.generation)
        if self.stopped():
            raise ConnectionError('Stopped before dispatch')
        self.sock.sendall(request)
        response = self.read(REQUEST.size + RESULT.size)
        rc, tick, generation, reserved = RESULT.unpack_from(response, REQUEST.size)
        if response[:REQUEST.size] != request or reserved or not 0 <= rc < len(REASONS):
            raise ConnectionError('Unmatched native response')
        if rc < 3 and (rc != (2 if binding else 0 if self.execute else 1)
                       or not frame.tick <= tick <= frame.tick+14 or generation <= 0
                       or (not binding and generation != self.generation)):
            raise ConnectionError('Unexpected submission mode, clock or generation')
        if binding:
            if rc != 2:
                raise ConnectionError('Cannot bind game thread: ' + REASONS[rc])
            if self.generation and (battle,owner,generation)!=(self.battle,self.owner,self.generation):
                raise ConnectionError('Native battle changed during clock recovery')
            self.battle, self.owner, self.generation = battle, owner, generation
        return dict(sequence=self.sequence, result=REASONS[rc], native_tick=tick, epoch=generation)

    def renew_unbound(self):
        """The app closes an idle socket after 600 s. Never replay any request."""
        if self.sequence or self.generation or self.stopped():
            raise ConnectionError('Only an unused waiting session can be renewed')
        return self.new_session()

    def new_session(self):
        """Start over with a new handshake, never transfer a battle binding."""
        if self.stopped():
            raise ConnectionError('Stopped before opening a new session')
        self.sock.close()
        sock = socket.create_connection(self.endpoint,timeout=2)
        try:
            sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            fresh = Link(sock,self.pid,self.engine,self.execute,self.stopped)
            fresh.apk,fresh.endpoint,fresh.engine = self.apk,self.endpoint,self.engine
            return fresh
        except BaseException:
            sock.close()
            raise


def check_artifacts(cfg, folder):
    report = json.loads((folder/'training.json').read_text(encoding='utf-8'))
    if (report['schema'] != 'localplay/1' or report['schema'] != cfg.profile['protocol']
            or folder/'training.apk' != cfg.root/cfg.profile['prepared_apk']
            or report['apk'] != cfg.profile['prepared_apk_sha256']
            or report['library'] != cfg.profile['native_library_sha256'] or report['engine'] != cfg.profile['engine_sha256']
            or report['registry'] != REGISTRY_SHA256 or report['apk'] != sha256(folder/'training.apk')
            or report['certificate'] != '149602b4ad5e17912630235d7cf8f44215fdd2b2399b8981abf95df51a72c8a1'):
        raise ValueError('Independent training build identity mismatch')
    cfg.reader()
    return report


@contextmanager
def connection(cfg, folder, execute, stopped):
    report = check_artifacts(cfg, folder)
    pid = check_reader_device(cfg, connect=True)
    if adb(cfg,'shell','pm list packages com.android.vending').startswith('package:'):
        raise ValueError('Only a no-Play-Store instance has been qualified')
    if installed_apk_hash(cfg) != report['apk']:
        raise ValueError('Stopped because the installed APK does not match the independent build. Check the device and game version.')
    port = int(adb(cfg,'forward','tcp:0','localabstract:nulls.training.cract1'))
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=2) as sock:
            sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            try:
                link = Link(sock,pid,report['engine'],execute,stopped)
            except ConnectionError:
                if not execute and not stopped():
                    from native_channel.Diagnose import main as diagnose
                    diagnose()
                raise
            link.apk = report['apk']
            link.endpoint,link.engine = ('127.0.0.1',port),report['engine']
            yield link
    finally:
        adb(cfg,'forward','--remove','tcp:'+str(port))
