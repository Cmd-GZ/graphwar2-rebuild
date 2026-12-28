"""Wire tap, wire state extractors, obstacle-free solvers, and parity validators.

Support module for `dual_end_physics_room.py` containing the passive transparent
loopback TCP wire tap (`LoopbackWireTap`, `FrameStreamParser`), Graphwar II
server-to-client event extractors, deterministic NormalFunction trajectory
solvers, strict `real_server_wire` contract validation, and intra-room
Host-vs-Peer parity comparison.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import json
import math
import re
import socket
import struct
import threading
import time

COMPUTATION_SOURCE_REAL_WIRE = 'real_server_wire'
COMPUTATION_SOURCE_SCRIPTED_MOCK = 'scripted_mock_server'

SCENARIO_ORIG_HOST = 'orig_server_rebuilt_peer'
SCENARIO_REBUILT_HOST = 'rebuilt_server_orig_peer'
ALL_SCENARIOS = (SCENARIO_ORIG_HOST, SCENARIO_REBUILT_HOST)

MAX_ABS_X = 25.0
MAX_ABS_Y = 15.0
TOTAL_LEN = 200.0
SHOT_STEP = 0.01
LENGTH_TOL = 0.001
MAX_BISECT_STEPS = 100
DEFAULT_OBSTACLE_PAD = 0.18
DEFAULT_CRATER_SHRINK = 0.12
MAX_PLAY_TURNS = 4

TIMER_MMSS_RE = re.compile(r'^\d{2}:\d{2}$')
SHA256_HEX_RE = re.compile(r'^[0-9a-f]{64}$')


class RealServerContractError(ValueError):
    """Raised when a scenario report violates the real_server_wire evidence contract."""


class WireTapProtocolError(ValueError):
    """Raised when the passive wire tap encounters malformed Graphwar II framing."""


# ---------------------------------------------------------------------------
# Passive Transparent Loopback Wire Tap (ZERO byte injection or mutation)
# ---------------------------------------------------------------------------

class FrameStreamParser:
    """Incremental parser for Graphwar II 2-byte big-endian length-prefixed JSON frames."""

    def __init__(self) -> None:
        self._buf = bytearray()

    @property
    def buffered_bytes(self) -> int:
        return len(self._buf)

    def feed(self, chunk: bytes) -> list[tuple[str, object, dict]]:
        if not chunk:
            return []
        self._buf.extend(chunk)
        frames: list[tuple[str, object, dict]] = []
        while len(self._buf) >= 2:
            size = (self._buf[0] << 8) | self._buf[1]
            if len(self._buf) < 2 + size:
                break
            raw_payload = bytes(self._buf[2 : 2 + size])
            del self._buf[: 2 + size]
            try:
                text = raw_payload.decode('utf-8')
                msg = json.loads(text)
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise WireTapProtocolError(
                    f'malformed JSON frame (len={size}): {exc}'
                ) from exc
            if not isinstance(msg, dict) or len(msg) != 1:
                raise WireTapProtocolError(
                    f'expected single-variant JSON event object, got {msg!r}'
                )
            kind, body = next(iter(msg.items()))
            if not isinstance(kind, str) or not kind:
                raise WireTapProtocolError(f'invalid event variant name: {kind!r}')
            frames.append((kind, body, msg))
        return frames


def encode_wire_frame(msg: dict) -> bytes:
    """Encode a single Graphwar II JSON frame (used by unit tests)."""
    body = json.dumps(msg, separators=(',', ':')).encode('utf-8')
    if len(body) > 0xFFFF:
        raise ValueError(f'frame payload too large: {len(body)}')
    return struct.pack('>H', len(body)) + body


def _connect_loopback_upstream(port: int, timeout: float = 5.0) -> socket.socket:
    last_exc: OSError | None = None
    for family, addr in (
        (socket.AF_INET6, ('::1', port)),
        (socket.AF_INET, ('127.0.0.1', port)),
    ):
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect(addr)
            sock.settimeout(None)
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            return sock
        except OSError as exc:
            last_exc = exc
            sock.close()
    raise OSError(f'failed to connect to loopback upstream port {port}: {last_exc}')


@dataclass
class _Forward:
    direction: str
    size: int = 0
    frames: list[tuple[str, object, dict]] | None = None


class LoopbackWireTap:
    """Passive transparent loopback TCP proxy that records every JSON frame verbatim.

    Forwards raw bytes unmodified between `127.0.0.1:<listen_port>` and the real
    host server on loopback `upstream_port`, strictly maintaining
    `injected_bytes == 0` and `modified_bytes == 0`.
    """

    def __init__(self, upstream_port: int, *, listen_host: str = '127.0.0.1') -> None:
        if listen_host not in ('127.0.0.1', '::1'):
            raise ValueError(f'wire tap must bind loopback only, got {listen_host!r}')
        self.upstream_port = int(upstream_port)
        self.listen_host = listen_host
        self._listener: socket.socket | None = None
        self.listen_port: int = 0
        self._stop = threading.Event()
        self._cond = threading.Condition()
        self._events: list[dict] = []
        self._seq = 0
        self._pending: deque[_Forward] = deque()
        self._threads: list[threading.Thread] = []
        self._active_sockets: list[socket.socket] = []
        self._errors: list[str] = []
        self.injected_bytes = 0
        self.modified_bytes = 0
        self.forwarded_c2s_bytes = 0
        self.forwarded_s2c_bytes = 0
        self.c2s_frame_count = 0
        self.s2c_frame_count = 0
        self.accepted_connections = 0

    @property
    def proxy_addr(self) -> str:
        return f'{self.listen_host}:{self.listen_port}'

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((self.listen_host, 0))
        sock.listen(4)
        sock.settimeout(0.1)
        self._listener = sock
        self.listen_port = int(sock.getsockname()[1])
        t = threading.Thread(target=self._accept_loop, name='gw2-wire-tap-accept', daemon=True)
        self._threads.append(t)
        t.start()

    def _accept_loop(self) -> None:
        assert self._listener is not None
        while not self._stop.is_set():
            try:
                client_sock, _ = self._listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                client_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass
            try:
                upstream_sock = _connect_loopback_upstream(self.upstream_port)
            except OSError as exc:
                with self._cond:
                    self._errors.append(f'upstream connect failed: {exc}')
                    self._cond.notify_all()
                client_sock.close()
                continue
            with self._cond:
                self.accepted_connections += 1
                self._active_sockets.extend((client_sock, upstream_sock))
                self._cond.notify_all()
            t_c2s = threading.Thread(
                target=self._pump,
                args=(client_sock, upstream_sock, 'c2s'),
                name='gw2-wire-tap-c2s',
                daemon=True,
            )
            t_s2c = threading.Thread(
                target=self._pump,
                args=(upstream_sock, client_sock, 's2c'),
                name='gw2-wire-tap-s2c',
                daemon=True,
            )
            self._threads.extend((t_c2s, t_s2c))
            t_c2s.start()
            t_s2c.start()

    def _pump(self, src: socket.socket, dst: socket.socket, direction: str) -> None:
        parser = FrameStreamParser()
        try:
            while not self._stop.is_set():
                chunk = src.recv(65536)
                if not chunk:
                    break
                # A peer can reply before sendall returns. Order observations at
                # receipt but publish only completed chunks. Never lock across I/O.
                item = _Forward(direction)
                with self._cond:
                    self._pending.append(item)
                frames = []
                try:
                    dst.sendall(chunk)
                    item.size = len(chunk)
                    frames = parser.feed(chunk)
                except WireTapProtocolError as exc:
                    with self._cond:
                        self._errors.append(f'{direction} parse error: {exc}')
                    break
                finally:
                    self._complete(item, frames)
        except OSError:
            pass
        finally:
            try:
                dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass

    def _complete(self, item: _Forward, frames: list[tuple[str, object, dict]]) -> None:
        with self._cond:
            item.frames = frames
            while self._pending and self._pending[0].frames is not None:
                sent = self._pending.popleft()
                if sent.direction == 'c2s':
                    self.forwarded_c2s_bytes += sent.size
                    self.c2s_frame_count += len(sent.frames)
                else:
                    self.forwarded_s2c_bytes += sent.size
                    self.s2c_frame_count += len(sent.frames)
                for kind, body, msg in sent.frames:
                    self._seq += 1
                    self._events.append({
                        'seq': self._seq,
                        'direction': sent.direction,
                        'kind': kind,
                        'body': body,
                        'msg': msg,
                    })
            self._cond.notify_all()

    def snapshot_events(self) -> list[dict]:
        with self._cond:
            return list(self._events)

    def errors(self) -> list[str]:
        with self._cond:
            return list(self._errors)

    def wait_for(self, predicate, *, timeout: float = 20.0, desc: str = 'wire condition') -> list[dict]:
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                if self._errors:
                    raise RuntimeError(f'wire tap errors while waiting for {desc}: {self._errors}')
                snap = list(self._events)
                if predicate(snap):
                    return snap
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    recent = [(e['seq'], e['direction'], e['kind']) for e in snap[-25:]]
                    raise TimeoutError(
                        f'timed out after {timeout:.1f}s waiting for {desc}; '
                        f'total_events={len(snap)} recent={recent}'
                    )
                self._cond.wait(timeout=min(remaining, 0.25))

    def integrity_summary(self) -> dict:
        with self._cond:
            return {
                'proxy_addr': self.proxy_addr,
                'upstream_port': self.upstream_port,
                'accepted_connections': self.accepted_connections,
                'injected_bytes': self.injected_bytes,
                'modified_bytes': self.modified_bytes,
                'forwarded_c2s_bytes': self.forwarded_c2s_bytes,
                'forwarded_s2c_bytes': self.forwarded_s2c_bytes,
                'c2s_frame_count': self.c2s_frame_count,
                's2c_frame_count': self.s2c_frame_count,
                'parse_errors': list(self._errors),
            }

    def stop(self) -> None:
        self._stop.set()
        if self._listener is not None:
            try:
                self._listener.close()
            except OSError:
                pass
            self._listener = None
        with self._cond:
            socks = list(self._active_sockets)
            self._active_sockets.clear()
        for sock in socks:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        for t in self._threads:
            t.join(timeout=1.5)

    def __enter__(self) -> LoopbackWireTap:
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.stop()
        return False


# ---------------------------------------------------------------------------
# Real Wire State & Summary Extractors (pure functions, unit-testable)
# ---------------------------------------------------------------------------

def extract_room_wire_state(events: list[dict]) -> dict:
    """Reconstruct current room topology, entities, obstacles, craters, and state from s2c wire events."""
    peer_connection_id: int | None = None
    players: dict[int, dict] = {}
    soldiers: dict[int, dict] = {}
    teams: dict[int, str] = {}
    names: dict[int, str] = {}
    positions: dict[int, dict] = {}
    alive: dict[int, bool] = {}
    obstacles: list[dict] = []
    craters: list[dict] = []
    game_states: list[str] = []
    turn_transitions: list[dict] = []
    current_turn: dict | None = None

    for ev in events:
        if ev.get('direction') != 's2c':
            continue
        kind = ev['kind']
        body = ev['body']
        if not isinstance(body, dict):
            continue
        if kind == 'NewConnection':
            cid = body.get('connection_id')
            if isinstance(cid, int) and not isinstance(cid, bool):
                peer_connection_id = cid
        elif kind == 'PlayerInfo':
            pid = body.get('player_id')
            cid = body.get('connection_id')
            if isinstance(pid, int) and isinstance(cid, int):
                players[pid] = {'player_id': pid, 'connection_id': cid}
        elif kind == 'SoldierInfo':
            sid = body.get('soldier_id')
            pid = body.get('player_id')
            if isinstance(sid, int) and isinstance(pid, int):
                soldiers[sid] = {'soldier_id': sid, 'player_id': pid}
        elif kind == 'EntityRemoved':
            eid = body.get('entity_id')
            if isinstance(eid, int):
                players.pop(eid, None)
                soldiers.pop(eid, None)
                positions.pop(eid, None)
                alive.pop(eid, None)
        elif kind == 'TeamInfo':
            eid = body.get('entity_id')
            team = body.get('team')
            if isinstance(eid, int) and isinstance(team, str):
                teams[eid] = team
        elif kind == 'NameInfo':
            eid = body.get('entity_id')
            name = body.get('name')
            if isinstance(eid, int) and isinstance(name, str):
                names[eid] = name
        elif kind == 'PosInfo':
            eid = body.get('entity_id')
            if isinstance(eid, int):
                positions[eid] = {
                    'entity_id': eid,
                    'pos_x': float(body['pos_x']),
                    'pos_y': float(body['pos_y']),
                    'radius': float(body['radius']),
                }
        elif kind == 'LifeInfo':
            eid = body.get('entity_id')
            val = body.get('alive')
            if isinstance(eid, int) and isinstance(val, bool):
                alive[eid] = val
        elif kind == 'ClearObstacles':
            obstacles = []
            craters = []
        elif kind == 'AddObstacle':
            obstacles.append({
                'pos_x': float(body['pos_x']),
                'pos_y': float(body['pos_y']),
                'radius': float(body['radius']),
            })
        elif kind == 'DestroyObstacle':
            craters.append({
                'pos_x': float(body['pos_x']),
                'pos_y': float(body['pos_y']),
                'radius': float(body['radius']),
            })
        elif kind == 'GameStateInfo':
            gs = body.get('game_state')
            if isinstance(gs, str):
                game_states.append(gs)
        elif kind == 'TurnInfo':
            pid = body.get('player_id')
            sid = body.get('soldier_id')
            if isinstance(pid, int) and isinstance(sid, int):
                rec = {
                    'seq': ev['seq'],
                    'player_id': pid,
                    'soldier_id': sid,
                    'team': teams.get(sid) or teams.get(pid),
                }
                turn_transitions.append(rec)
                current_turn = rec

    for pid, pinfo in players.items():
        pinfo['team'] = teams.get(pid)
        pinfo['name'] = names.get(pid)
        pinfo['role'] = (
            'peer'
            if peer_connection_id is not None and pinfo['connection_id'] == peer_connection_id
            else 'host'
        )
    for sid, sinfo in soldiers.items():
        sinfo['team'] = teams.get(sid)
        sinfo['alive'] = alive.get(sid)
        if sid in positions:
            sinfo['pos'] = positions[sid]

    initial_entities = [
        positions[sid]
        for sid in sorted(soldiers.keys())
        if sid in positions
    ]
    return {
        'peer_connection_id': peer_connection_id,
        'players': players,
        'soldiers': soldiers,
        'teams': teams,
        'names': names,
        'positions': positions,
        'alive': alive,
        'initial_entities': initial_entities,
        'obstacles': obstacles,
        'craters': craters,
        'game_states': game_states,
        'latest_game_state': game_states[-1] if game_states else None,
        'turn_transitions': turn_transitions,
        'current_turn': current_turn,
    }


def extract_wire_deaths(events: list[dict]) -> list[dict]:
    """Extract real server-computed `LifeInfo(alive=false)` deaths with queued/effect ticks."""
    queued_ticks: dict[int, list[int]] = {}
    death_effects: dict[int, list[dict]] = {}
    positions: dict[int, tuple[float, float]] = {}
    deaths: list[dict] = []

    for ev in events:
        if ev.get('direction') != 's2c':
            continue
        kind = ev['kind']
        body = ev['body']
        if not isinstance(body, dict):
            continue
        if kind == 'PosInfo' and isinstance(body.get('entity_id'), int):
            positions[body['entity_id']] = (float(body['pos_x']), float(body['pos_y']))
        elif kind == 'LifeQueuedDeath':
            eid = body.get('entity_id')
            tick = body.get('tick')
            if isinstance(eid, int) and isinstance(tick, int):
                queued_ticks.setdefault(eid, []).append(tick)
        elif kind == 'EffectInfo' and body.get('effect_type') in (
            'DeathEffect', 'AshEffect', 'SparkEffect', 'Death', 'Ash', 'Spark',
        ):
            ex, ey = float(body['pos_x']), float(body['pos_y'])
            for eid, (px, py) in positions.items():
                if math.hypot(ex - px, ey - py) < 0.05:
                    death_effects.setdefault(eid, []).append({
                        'effect_type': body['effect_type'],
                        'start_tick': int(body['start_tick']),
                        'pos': [ex, ey],
                    })
        elif kind == 'LifeInfo' and body.get('alive') is False:
            eid = body.get('entity_id')
            if isinstance(eid, int):
                q_list = queued_ticks.get(eid) or []
                q_tick = q_list.pop(0) if q_list else None
                eff_list = death_effects.get(eid) or []
                eff = eff_list.pop(0) if eff_list else None
                deaths.append({
                    'entity_id': eid,
                    'alive': False,
                    'queued_tick': q_tick,
                    'life_info_seq': ev['seq'],
                    'death_effect': eff,
                })
    return deaths


def extract_wire_trajectory_summaries(
    events: list[dict],
    turn_line_summaries: list[dict] | None = None,
) -> list[dict]:
    """Extract per-shot real server trajectory summaries from wire events and optional Line2D watches."""
    summaries: list[dict] = []
    pending_by_shooter: dict[int, dict] = {}
    turn_index = 0

    for ev in events:
        if ev.get('direction') != 's2c':
            continue
        kind = ev['kind']
        body = ev['body']
        if not isinstance(body, dict):
            continue

        if kind == 'FunctionFire':
            sid = body.get('soldier_id')
            if isinstance(sid, int):
                turn_index += 1
                rec = {
                    'turn': turn_index,
                    'shooter_id': sid,
                    'fire_seq': ev['seq'],
                    'raw_function': None,
                    'corrected_function': None,
                    'wire_start_point': None,
                    'wire_end_x': None,
                    'wire_active_tick': None,
                    'wire_explosion_point': None,
                    'wire_explosion_tick': None,
                    'first_point': None,
                    'last_point': None,
                    'point_count': None,
                    'points_sha256': None,
                }
                summaries.append(rec)
                pending_by_shooter[sid] = rec
        elif kind == 'FunctionInfo':
            oid = body.get('owner_id')
            corr = body.get('corrected_function')
            if isinstance(oid, int) and corr is not None and oid in pending_by_shooter:
                rec = pending_by_shooter[oid]
                rec['raw_function'] = body.get('function')
                rec['corrected_function'] = corr
        elif kind == 'FunctionPoints':
            oid = body.get('owner_id')
            if isinstance(oid, int) and oid in pending_by_shooter:
                rec = pending_by_shooter[oid]
                rec['wire_start_point'] = [float(body['start_x']), float(body['start_y'])]
                rec['wire_end_x'] = float(body['end_x'])
        elif kind == 'FunctionActive':
            oid = body.get('owner_id')
            if isinstance(oid, int) and oid in pending_by_shooter:
                rec = pending_by_shooter[oid]
                rec['wire_active_tick'] = int(body['active_tick'])
        elif kind == 'EffectInfo' and body.get('effect_type') in ('ExplosionEffect', 'Explosion'):
            # Attach the Explosion effect to the most recent fired shot without one.
            for rec in reversed(summaries):
                if rec['wire_explosion_point'] is None:
                    rec['wire_explosion_point'] = [float(body['pos_x']), float(body['pos_y'])]
                    rec['wire_explosion_tick'] = int(body['start_tick'])
                    break

    if turn_line_summaries:
        for idx, rec in enumerate(summaries):
            if idx < len(turn_line_summaries):
                line = turn_line_summaries[idx]
                if isinstance(line, dict):
                    rec['first_point'] = line.get('first_point')
                    rec['last_point'] = line.get('last_point')
                    rec['point_count'] = line.get('point_count')
                    rec['points_sha256'] = line.get('points_sha256')
    return summaries


# ---------------------------------------------------------------------------
# Deterministic Obstacle-Free Trajectory & Safe Miss Solvers
# ---------------------------------------------------------------------------

def _round3_offset(offset: float) -> float:
    """Match GraphwarShotCalculator::format_offset (`{value:.3}` signed 3-decimal rounding)."""
    mag = float(f'{abs(offset):.3f}')
    return -mag if offset < 0.0 else mag


def _point_hits_obstacle(
    x: float,
    y: float,
    obstacles: list[dict],
    craters: list[dict] = (),
    *,
    obstacle_pad: float = DEFAULT_OBSTACLE_PAD,
    crater_shrink: float = DEFAULT_CRATER_SHRINK,
) -> bool:
    for cr in craters:
        rad = float(cr['radius']) - crater_shrink
        if rad > 0.0 and math.hypot(x - float(cr['pos_x']), y - float(cr['pos_y'])) < rad:
            return False
    for ob in obstacles:
        rad = float(ob['radius']) + obstacle_pad
        if math.hypot(x - float(ob['pos_x']), y - float(ob['pos_y'])) <= rad:
            return True
    return False


def _format_signed_term(coeff: float, body: str, *, first: bool, decimals: int = 6) -> str:
    mag = abs(coeff)
    num = f'{mag:.{decimals}f}'
    if first:
        return f'-{num}*{body}' if coeff < 0.0 else f'{num}*{body}'
    return f'-{num}*{body}' if coeff < 0.0 else f'+{num}*{body}'


def format_polynomial_wave_expr(
    *,
    c3: float = 0.0,
    c2: float = 0.0,
    c1: float = 0.0,
    amp: float = 0.0,
    freq: float = 0.0,
    u0: float = 0.0,
) -> tuple[str, tuple[float, float, float, float, float, float]]:
    """Format a Graphwar II expression using only fixed-point decimals (never `e` notation).

    Returns `(expr, (rc3, rc2, rc1, ramp, rfreq, ru0))` where the tuple holds the
    exact rounded numeric values present in `expr`, so our local simulator evaluates
    the identical polynomial parsed by the game engine.
    """
    rc3 = float(f'{c3:.7f}')
    rc2 = float(f'{c2:.6f}')
    rc1 = float(f'{c1:.6f}')
    ramp = float(f'{amp:.4f}')
    rfreq = float(f'{freq:.6f}')
    ru0 = float(f'{u0:.6f}')

    parts: list[str] = []
    if abs(rc3) >= 1e-7:
        parts.append(_format_signed_term(rc3, 'x*x*x', first=not parts, decimals=7))
    if abs(rc2) >= 1e-6:
        parts.append(_format_signed_term(rc2, 'x*x', first=not parts, decimals=6))
    if abs(rc1) >= 1e-6:
        parts.append(_format_signed_term(rc1, 'x', first=not parts, decimals=6))
    if abs(ramp) >= 1e-4 and abs(rfreq) >= 1e-6:
        shift = f'x+{-ru0:.6f}' if ru0 < 0.0 else f'x-{ru0:.6f}'
        sin_body = f'sin({rfreq:.6f}*({shift}))'
        parts.append(_format_signed_term(ramp, sin_body, first=not parts, decimals=4))

    expr = ''.join(parts) if parts else '0'
    return expr, (rc3, rc2, rc1, ramp, rfreq, ru0)


def _eval_poly_wave(
    u: float,
    params: tuple[float, float, float, float, float, float],
) -> float:
    rc3, rc2, rc1, ramp, rfreq, ru0 = params
    y = ((rc3 * u + rc2) * u + rc1) * u
    if ramp != 0.0 and rfreq != 0.0:
        y += ramp * math.sin(rfreq * (u - ru0))
    return y


def simulate_curve(
    fn,
    *,
    x0: float,
    y0: float,
    flip: bool,
    obstacles: list[dict],
    craters: list[dict] = (),
    target_xy: tuple[float, float],
    target_radius: float,
    step: float = SHOT_STEP,
    obstacle_pad: float = DEFAULT_OBSTACLE_PAD,
    board_margin: float = 0.0,
) -> dict:
    """Simulate a NormalFunction trajectory with exact GraphwarShotCalculator bisection + offset."""
    u0 = -x0 if flip else x0
    offset = _round3_offset(y0 - fn(u0))
    u = u0
    y = y0
    tx, ty = target_xy
    budget = max(1, int(TOTAL_LEN / step))
    max_x = MAX_ABS_X - board_margin
    max_y = MAX_ABS_Y - board_margin

    points_count = 1
    hit_obstacle = False
    hit_target = False
    obstacle_point: tuple[float, float] | None = None
    min_target_dist = math.hypot(x0 - tx, y0 - ty)
    last_point = (x0, y0)

    if _point_hits_obstacle(x0, y0, obstacles, craters, obstacle_pad=obstacle_pad):
        return {
            'point_count': 1,
            'hit_obstacle': True,
            'hit_target': False,
            'min_target_dist': min_target_dist,
            'obstacle_point': (x0, y0),
            'first_point': (x0, y0),
            'last_point': (x0, y0),
        }

    for _ in range(budget):
        lo = u
        hi = u + step
        found = False
        mid = u
        next_y = y
        for _b in range(MAX_BISECT_STEPS):
            mid = (lo + hi) * 0.5
            h = mid - u
            next_y = fn(mid) + offset
            chord = math.hypot(h, next_y - y)
            if not (LENGTH_TOL > abs(chord - step)):
                if chord > step or math.isnan(chord):
                    hi = mid
                else:
                    lo = mid
                continue
            half = (u + mid) * 0.5
            half_y = fn(half) + offset
            if not (chord > math.hypot(half - u, half_y - y)):
                lo = u
                hi = half
                continue
            found = True
            break
        if not found:
            break
        if (
            math.isnan(mid)
            or math.isnan(next_y)
            or abs(mid) > max_x
            or abs(next_y) > max_y
        ):
            break
        wx = -mid if flip else mid
        points_count += 1
        last_point = (wx, next_y)
        if _point_hits_obstacle(wx, next_y, obstacles, craters, obstacle_pad=obstacle_pad):
            hit_obstacle = True
            obstacle_point = (wx, next_y)
            break
        dist = math.hypot(wx - tx, next_y - ty)
        if dist < min_target_dist:
            min_target_dist = dist
        if dist < target_radius:
            hit_target = True
            # Keep scanning only if we want exact min_target_dist; stopping once inside core is plenty.
            if dist < target_radius * 0.45:
                break
        u = mid
        y = next_y

    return {
        'point_count': points_count,
        'hit_obstacle': hit_obstacle,
        'hit_target': hit_target,
        'min_target_dist': min_target_dist,
        'obstacle_point': obstacle_point,
        'first_point': (x0, y0),
        'last_point': last_point,
    }


def solve_safe_miss_expression(
    shooter: dict,
    target: dict,
    *,
    flip: bool,
    obstacles: list[dict],
    craters: list[dict] = (),
) -> dict:
    """Choose a short, guaranteed non-lethal miss expression for Turn 1."""
    x0, y0 = float(shooter['pos_x']), float(shooter['pos_y'])
    tx, ty = float(target['pos_x']), float(target['pos_y'])
    tr = float(target['radius'])

    candidates = [
        ('20*x', lambda u: 20.0 * u),
        ('-20*x', lambda u: -20.0 * u),
        ('15*x', lambda u: 15.0 * u),
        ('-15*x', lambda u: -15.0 * u),
        ('10*x', lambda u: 10.0 * u),
        ('-10*x', lambda u: -10.0 * u),
        ('6*x', lambda u: 6.0 * u),
        ('-6*x', lambda u: -6.0 * u),
        ('3*x', lambda u: 3.0 * u),
        ('-3*x', lambda u: -3.0 * u),
        ('1*x', lambda u: 1.0 * u),
        ('-1*x', lambda u: -1.0 * u),
        ('0', lambda u: 0.0),
    ]
    best_fallback: dict | None = None
    for expr, fn in candidates:
        sim = simulate_curve(
            fn,
            x0=x0,
            y0=y0,
            flip=flip,
            obstacles=obstacles,
            craters=craters,
            target_xy=(tx, ty),
            target_radius=tr + 0.5,
            step=0.02,
            obstacle_pad=0.05,
        )
        # Prefer a fast, clean miss: enough points to clearly render Line2D (>= 12 at step 0.02 -> >= 24 at 0.01)
        # and far from target (>= tr + 2.0) and reasonably short (<= 1500 at 0.02 -> <= 3000 at 0.01).
        if (
            not sim['hit_target']
            and sim['min_target_dist'] >= tr + 2.0
            and 12 <= sim['point_count'] <= 1500
        ):
            exact = simulate_curve(
                fn,
                x0=x0,
                y0=y0,
                flip=flip,
                obstacles=obstacles,
                craters=craters,
                target_xy=(tx, ty),
                target_radius=tr + 0.25,
                step=SHOT_STEP,
                obstacle_pad=0.05,
            )
            if not exact['hit_target'] and exact['point_count'] >= 20:
                return {
                    'expr': expr,
                    'expected_hit': False,
                    'min_target_dist': exact['min_target_dist'],
                    'estimated_points': exact['point_count'],
                }
        if not sim['hit_target']:
            score = (sim['min_target_dist'], min(sim['point_count'], 200))
            if best_fallback is None or score > best_fallback['score']:
                best_fallback = {
                    'score': score,
                    'expr': expr,
                    'expected_hit': False,
                    'min_target_dist': sim['min_target_dist'],
                    'estimated_points': sim['point_count'] * 2,
                }
    if best_fallback is not None:
        best_fallback.pop('score', None)
        return best_fallback
    return {
        'expr': '20*x',
        'expected_hit': False,
        'min_target_dist': 0.0,
        'estimated_points': 10,
    }


def _evaluate_hit_candidate(
    *,
    c3: float,
    c2: float,
    c1: float,
    amp: float,
    freq: float,
    u0: float,
    x0: float,
    y0: float,
    tx: float,
    ty: float,
    tr: float,
    flip: bool,
    obstacles: list[dict],
    craters: list[dict],
    obstacle_pad: float,
    family: str,
) -> tuple[dict | None, dict]:
    expr, params = format_polynomial_wave_expr(
        c3=c3, c2=c2, c1=c1, amp=amp, freq=freq, u0=u0,
    )

    def fn(u, p=params):
        return _eval_poly_wave(u, p)

    coarse = simulate_curve(
        fn,
        x0=x0,
        y0=y0,
        flip=flip,
        obstacles=obstacles,
        craters=craters,
        target_xy=(tx, ty),
        target_radius=max(0.15, tr * 0.65),
        step=0.08,
        obstacle_pad=obstacle_pad,
        board_margin=0.15,
    )
    if coarse['hit_target'] and not coarse['hit_obstacle']:
        exact = simulate_curve(
            fn,
            x0=x0,
            y0=y0,
            flip=flip,
            obstacles=obstacles,
            craters=craters,
            target_xy=(tx, ty),
            target_radius=max(0.12, tr * 0.65),
            step=SHOT_STEP,
            obstacle_pad=obstacle_pad,
            board_margin=0.10,
        )
        if exact['hit_target'] and not exact['hit_obstacle']:
            return {
                'expr': expr,
                'family': family,
                'expected_hit': True,
                'min_target_dist': exact['min_target_dist'],
                'estimated_points': exact['point_count'],
            }, exact
    return None, coarse


def solve_hitting_expression(
    shooter: dict,
    target: dict,
    *,
    flip: bool,
    obstacles: list[dict],
    craters: list[dict] = (),
) -> dict:
    """Find a deterministic obstacle-free curve from `shooter` to `target` in NormalFunction mode.

    Uses the exact Graphwar II coordinate transform (`u = -x` for Team 2, `u = x` for Team 1)
    and auto-offset `y(u) = f(u) - round3(f(u0) - y0)`:
      - Tier 1: Quadratic sweep `c2*x*x + c1*x`
      - Tier 2: Cubic S-curve sweep `c3*x*x*x + c2*x*x + c1*x`
      - Tier 3: Quadratic + zero-pinned sinusoidal wave `c2*x*x + c1*x + A*sin(k*pi*(x-u0)/(u1-u0))`
      - Tier 4: Relaxed obstacle margin / closest-approach crater carver fallback
    """
    x0, y0 = float(shooter['pos_x']), float(shooter['pos_y'])
    tx, ty = float(target['pos_x']), float(target['pos_y'])
    tr = float(target['radius'])
    u0 = -x0 if flip else x0
    u1 = -tx if flip else tx
    du = u1 - u0
    if du <= 1e-6:
        raise ValueError(f'target is not ahead of shooter in firing direction: u0={u0}, u1={u1}')
    slope = (ty - y0) / du

    quad_a_vals = [0.0]
    for step_a in (
        0.002, 0.004, 0.006, 0.008, 0.010, 0.013, 0.016, 0.020, 0.025, 0.030,
        0.036, 0.042, 0.050, 0.060, 0.072, 0.085, 0.100, 0.120, 0.145,
    ):
        quad_a_vals.extend((step_a, -step_a))

    best_partial: dict | None = None

    def _record_partial(expr: str, family: str, sim: dict) -> None:
        nonlocal best_partial
        d = sim['min_target_dist']
        if best_partial is None or d < best_partial['min_target_dist']:
            best_partial = {
                'expr': expr,
                'family': family,
                'expected_hit': False,
                'min_target_dist': d,
                'estimated_points': sim['point_count'] * 8,
            }

    for pad in (DEFAULT_OBSTACLE_PAD, 0.10):
        # Tier 1: Linear & Quadratic family
        for a in quad_a_vals:
            c2 = a
            c1 = slope - a * (u0 + u1)
            fam = 'linear' if a == 0.0 else 'quadratic'
            hit, sim = _evaluate_hit_candidate(
                c3=0.0, c2=c2, c1=c1, amp=0.0, freq=0.0, u0=u0,
                x0=x0, y0=y0, tx=tx, ty=ty, tr=tr, flip=flip,
                obstacles=obstacles, craters=craters, obstacle_pad=pad, family=fam,
            )
            if hit is not None:
                return hit
            if pad == DEFAULT_OBSTACLE_PAD:
                expr, _ = format_polynomial_wave_expr(c2=c2, c1=c1)
                _record_partial(expr, fam, sim)

        # Tier 2: Cubic S-curve family
        c3_vals = [0.00025, -0.00025, 0.0006, -0.0006, 0.0012, -0.0012, 0.0022, -0.0022, 0.0038, -0.0038]
        a_sub = [0.0, 0.008, -0.008, 0.020, -0.020, 0.040, -0.040]
        for c3 in c3_vals:
            for a in a_sub:
                c2 = a
                c1 = slope - c3 * (u0 * u0 + u0 * u1 + u1 * u1) - c2 * (u0 + u1)
                hit, sim = _evaluate_hit_candidate(
                    c3=c3, c2=c2, c1=c1, amp=0.0, freq=0.0, u0=u0,
                    x0=x0, y0=y0, tx=tx, ty=ty, tr=tr, flip=flip,
                    obstacles=obstacles, craters=craters, obstacle_pad=pad, family='cubic',
                )
                if hit is not None:
                    return hit
                if pad == DEFAULT_OBSTACLE_PAD:
                    expr, _ = format_polynomial_wave_expr(c3=c3, c2=c2, c1=c1)
                    _record_partial(expr, 'cubic', sim)

        # Tier 3: Sinusoidal wave family (zero at u0 and u1)
        for k in (1, 2, 3):
            freq = k * math.pi / du
            for amp in (2.0, -2.0, 4.0, -4.0, 6.5, -6.5, 9.0, -9.0):
                for a in (0.0, 0.012, -0.012, 0.030, -0.030):
                    c2 = a
                    c1 = slope - c2 * (u0 + u1)
                    hit, sim = _evaluate_hit_candidate(
                        c3=0.0, c2=c2, c1=c1, amp=amp, freq=freq, u0=u0,
                        x0=x0, y0=y0, tx=tx, ty=ty, tr=tr, flip=flip,
                        obstacles=obstacles, craters=craters, obstacle_pad=pad, family=f'sine_k{k}',
                    )
                    if hit is not None:
                        return hit
                    if pad == DEFAULT_OBSTACLE_PAD:
                        expr, _ = format_polynomial_wave_expr(c2=c2, c1=c1, amp=amp, freq=freq, u0=u0)
                        _record_partial(expr, f'sine_k{k}', sim)

    assert best_partial is not None
    return best_partial


# ---------------------------------------------------------------------------
# Real Server Evidence Contract Validation
# ---------------------------------------------------------------------------

def _is_finite_pair(val) -> bool:
    return (
        isinstance(val, (list, tuple))
        and len(val) == 2
        and all(
            not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(float(v))
            for v in val
        )
    )


def validate_real_server_scenario_evidence(entry: dict) -> list[str]:
    """Validate that a scenario entry satisfies the strict `real_server_wire` contract.

    Returns a list of contract violation strings (empty means valid).
    """
    errors: list[str] = []
    if not isinstance(entry, dict):
        return ['scenario entry must be a dict']

    src = entry.get('computation_source')
    if src != COMPUTATION_SOURCE_REAL_WIRE:
        errors.append(
            f'computation_source must be {COMPUTATION_SOURCE_REAL_WIRE!r}, got {src!r}'
        )

    tap = entry.get('wire_tap')
    if not isinstance(tap, dict):
        errors.append('missing wire_tap integrity record')
    else:
        if tap.get('injected_bytes') != 0:
            errors.append(f'wire_tap injected_bytes must be 0, got {tap.get("injected_bytes")!r}')
        if tap.get('modified_bytes') != 0:
            errors.append(f'wire_tap modified_bytes must be 0, got {tap.get("modified_bytes")!r}')
        if not isinstance(tap.get('s2c_frame_count'), int) or tap['s2c_frame_count'] <= 0:
            errors.append(f'wire_tap s2c_frame_count must be > 0, got {tap.get("s2c_frame_count")!r}')
        if tap.get('parse_errors'):
            errors.append(f'wire_tap recorded parse errors: {tap["parse_errors"]!r}')

    if entry.get('identical_fixed_input') is not True:
        errors.append(
            f'intra-room identical_fixed_input must be True, got {entry.get("identical_fixed_input")!r}'
        )

    entities = entry.get('initial_entities')
    if not isinstance(entities, list) or len(entities) < 2:
        errors.append(f'initial_entities must contain >= 2 soldiers, got {entities!r}')

    exprs = entry.get('submitted_expressions')
    if (
        not isinstance(exprs, list)
        or len(exprs) < 2
        or not all(isinstance(s, str) and s.strip() != '' for s in exprs)
    ):
        errors.append(f'submitted_expressions must contain >= 2 non-empty expressions, got {exprs!r}')

    trajs = entry.get('wire_trajectory_summaries')
    if not isinstance(trajs, list) or len(trajs) < 2:
        errors.append(f'wire_trajectory_summaries must contain >= 2 real shots, got {trajs!r}')
    else:
        for i, t in enumerate(trajs):
            if not isinstance(t, dict):
                errors.append(f'wire_trajectory_summaries[{i}] must be a dict')
                continue
            if isinstance(t.get('shooter_id'), bool) or not isinstance(t.get('shooter_id'), int):
                errors.append(f'wire_trajectory_summaries[{i}].shooter_id invalid: {t.get("shooter_id")!r}')
            corr = t.get('corrected_function')
            if not isinstance(corr, str) or not corr.strip():
                errors.append(f'wire_trajectory_summaries[{i}].corrected_function missing/empty')
            if not _is_finite_pair(t.get('wire_start_point')):
                errors.append(f'wire_trajectory_summaries[{i}].wire_start_point invalid')
            end_x = t.get('wire_end_x')
            if isinstance(end_x, bool) or not isinstance(end_x, (int, float)) or not math.isfinite(float(end_x)):
                errors.append(f'wire_trajectory_summaries[{i}].wire_end_x invalid: {end_x!r}')
            if not _is_finite_pair(t.get('first_point')):
                errors.append(f'wire_trajectory_summaries[{i}].first_point missing/invalid')
            if not _is_finite_pair(t.get('last_point')):
                errors.append(f'wire_trajectory_summaries[{i}].last_point missing/invalid')
            pc = t.get('point_count')
            if isinstance(pc, bool) or not isinstance(pc, int) or pc < 2:
                errors.append(f'wire_trajectory_summaries[{i}].point_count must be int >= 2, got {pc!r}')
            sha = t.get('points_sha256')
            if not isinstance(sha, str) or not SHA256_HEX_RE.match(sha):
                errors.append(f'wire_trajectory_summaries[{i}].points_sha256 invalid: {sha!r}')

    deaths = entry.get('wire_deaths')
    if not isinstance(deaths, list) or len(deaths) < 1:
        errors.append('wire_deaths must contain >= 1 real LifeInfo(alive=false) death')
    else:
        for i, d in enumerate(deaths):
            if (
                not isinstance(d, dict)
                or isinstance(d.get('entity_id'), bool)
                or not isinstance(d.get('entity_id'), int)
                or d.get('alive') is not False
            ):
                errors.append(f'wire_deaths[{i}] malformed: {d!r}')

    turns = entry.get('wire_turn_transitions')
    if not isinstance(turns, list) or len(turns) < 2:
        errors.append('wire_turn_transitions must contain >= 2 real TurnInfo announcements')
    else:
        distinct_players = {
            t.get('player_id')
            for t in turns
            if isinstance(t, dict) and isinstance(t.get('player_id'), int) and not isinstance(t.get('player_id'), bool)
        }
        if len(distinct_players) < 2:
            errors.append(
                f'wire_turn_transitions must transition between >= 2 distinct players, got {sorted(distinct_players)}'
            )

    states = entry.get('wire_game_states')
    if not isinstance(states, list):
        errors.append('wire_game_states missing')
    else:
        for req_state in ('WaitingForFunctions', 'ExecutingResults', 'EndingGame'):
            if req_state not in states:
                errors.append(f'wire_game_states missing required server state {req_state!r}')

    parity = entry.get('client_parity')
    if not isinstance(parity, dict) or parity.get('ok') is not True:
        errors.append(
            f'client_parity failed: {parity.get("divergences") if isinstance(parity, dict) else parity!r}'
        )

    return errors


# ---------------------------------------------------------------------------
# Host-vs-Peer Intra-Room Parity Comparator
# ---------------------------------------------------------------------------

def _timer_to_seconds(text: str | None) -> int | None:
    if not isinstance(text, str):
        return None
    if not TIMER_MMSS_RE.match(text):
        return None
    mins, secs = text.split(':')
    return int(mins) * 60 + int(secs)


def compare_host_peer_room_parity(
    *,
    wire_state: dict,
    wire_trajectories: list[dict],
    wire_deaths: list[dict],
    host_play_prep: dict,
    peer_play_prep: dict,
    turn_observations: list[dict],
    host_endgame: dict,
    peer_endgame: dict,
) -> dict:
    """Compare Host and Peer client observations within the same real server room."""
    divergences: list[dict] = []

    def _check_eq(field: str, host_val, peer_val) -> None:
        if host_val != peer_val:
            divergences.append({'field': field, 'host': host_val, 'peer': peer_val})

    # 1. Verify BOTH clients rendered both soldiers at the exact wire PosInfo board coords.
    expected_coords = sorted(
        (round(float(e['pos_x']), 3), round(float(e['pos_y']), 3))
        for e in wire_state['initial_entities']
    )
    for role, prep in (('host', host_play_prep), ('peer', peer_play_prep)):
        rendered = prep.get('rendered_entities') or []
        if len(rendered) != len(expected_coords):
            divergences.append({
                'field': f'initial_rendered_count.{role}',
                'host': len(rendered) if role == 'host' else len(expected_coords),
                'peer': len(rendered) if role == 'peer' else len(expected_coords),
                'detail': f'expected {len(expected_coords)} soldiers, got {rendered!r}',
            })
        else:
            got_coords = sorted(
                (round(float(r['board_x']), 3), round(float(r['board_y']), 3))
                for r in rendered
            )
            for idx, ((ex, ey), (gx, gy)) in enumerate(zip(expected_coords, got_coords)):
                if abs(ex - gx) > 0.05 or abs(ey - gy) > 0.05:
                    divergences.append({
                        'field': f'initial_rendered_pos[{idx}].{role}',
                        'expected': [ex, ey],
                        'observed': [gx, gy],
                    })

    # 2. Per-turn parity: OffsetLabel, ViewFunctionsLabel, TimerLabel/turn state, Line2D.
    per_turn_summary: list[dict] = []
    for obs in turn_observations:
        tnum = obs['turn']
        h = obs['host']
        p = obs['peer']
        traj = wire_trajectories[tnum - 1] if tnum - 1 < len(wire_trajectories) else None

        _check_eq(f'turn{tnum}.offset_label_on_shot', h.get('offset_label_during_shot'), p.get('offset_label_during_shot'))
        _check_eq(f'turn{tnum}.input_text_on_shot', h.get('input_text_during_shot'), p.get('input_text_during_shot'))
        _check_eq(f'turn{tnum}.view_functions_visible', h.get('view_functions_visible'), p.get('view_functions_visible'))
        _check_eq(f'turn{tnum}.view_functions_text', h.get('view_functions_text'), p.get('view_functions_text'))

        # Verify ViewFunctionsLabel contains the real shot expression/corrected function
        # (GraphwarPlayScreenControl wraps operators with U+200B zero-width space for line wrapping).
        vf_text = h.get('view_functions_text') or ''
        if traj and traj.get('corrected_function'):
            vf_norm = vf_text.replace('\u200b', '').replace(' ', '')
            corr_norm = traj['corrected_function'].replace('\u200b', '').replace(' ', '')
            if corr_norm not in vf_norm:
                divergences.append({
                    'field': f'turn{tnum}.view_functions_contains_corrected',
                    'expected_substr': traj['corrected_function'],
                    'observed': vf_text,
                })

        # Line2D curve presence, vertex count, endpoints, and SHA-256 parity.
        _check_eq(f'turn{tnum}.line_present', h.get('line_present'), p.get('line_present'))
        if h.get('line_present') is not True:
            divergences.append({'field': f'turn{tnum}.line_present_true', 'host': h.get('line_present'), 'peer': p.get('line_present')})
        _check_eq(f'turn{tnum}.line_point_count', h.get('point_count'), p.get('point_count'))
        _check_eq(f'turn{tnum}.line_points_sha256', h.get('points_sha256'), p.get('points_sha256'))

        # Cross-check Line2D start/end against wire FunctionPoints & Explosion EffectInfo.
        if traj and _is_finite_pair(h.get('first_point')) and _is_finite_pair(traj.get('wire_start_point')):
            dx0 = abs(float(h['first_point'][0]) - float(traj['wire_start_point'][0]))
            dy0 = abs(float(h['first_point'][1]) - float(traj['wire_start_point'][1]))
            if dx0 > 0.02 or dy0 > 0.02:
                divergences.append({
                    'field': f'turn{tnum}.line_first_matches_wire_start',
                    'line_first': h['first_point'],
                    'wire_start': traj['wire_start_point'],
                })
        if traj and _is_finite_pair(h.get('last_point')) and traj.get('wire_end_x') is not None:
            dxn = abs(float(h['last_point'][0]) - float(traj['wire_end_x']))
            if dxn > 0.05:
                divergences.append({
                    'field': f'turn{tnum}.line_last_matches_wire_end_x',
                    'line_last': h['last_point'],
                    'wire_end_x': traj['wire_end_x'],
                })

        # TimerLabel & turn editability state check.
        ht, pt = h.get('timer_label'), p.get('timer_label')
        ht_sec, pt_sec = _timer_to_seconds(ht), _timer_to_seconds(pt)
        if ht != pt:
            if ht_sec is None or pt_sec is None or abs(ht_sec - pt_sec) > 2:
                divergences.append({'field': f'turn{tnum}.timer_label', 'host': ht, 'peer': pt})

        if obs.get('is_final_turn'):
            pass
        else:
            # After Turn 1 transition to Turn 2, exactly one client must be editable!
            he, pe = h.get('input_editable'), p.get('input_editable')
            next_role = obs.get('next_active_role')
            expected_he = next_role == 'host'
            expected_pe = next_role == 'peer'
            if he != expected_he or pe != expected_pe:
                divergences.append({
                    'field': f'turn{tnum}.post_transition_editable',
                    'expected': {'host': expected_he, 'peer': expected_pe},
                    'observed': {'host': he, 'peer': pe},
                })

        per_turn_summary.append({
            'turn': tnum,
            'active_role': obs['active_role'],
            'expr': obs['expr'],
            'offset_label_host': h.get('offset_label_during_shot'),
            'offset_label_peer': p.get('offset_label_during_shot'),
            'line_present_host': h.get('line_present'),
            'line_present_peer': p.get('line_present'),
            'line_point_count_host': h.get('point_count'),
            'line_point_count_peer': p.get('point_count'),
            'line_points_sha256_host': h.get('points_sha256'),
            'line_points_sha256_peer': p.get('points_sha256'),
            'timer_label_host': ht,
            'timer_label_peer': pt,
            'view_functions_match': h.get('view_functions_text') == p.get('view_functions_text'),
        })

    # 3. EndGamePopUp parity: popup visibility, TeamVictoryLabel, perspective SelfVictoryLabel, visible victory slot cosmetics.
    _check_eq('endgame.popup_visible', host_endgame.get('popup_visible'), peer_endgame.get('popup_visible'))
    if host_endgame.get('popup_visible') is not True:
        divergences.append({'field': 'endgame.popup_visible_true', 'host': host_endgame.get('popup_visible'), 'peer': peer_endgame.get('popup_visible')})
    _check_eq('endgame.team_label', host_endgame.get('team_label'), peer_endgame.get('team_label'))
    _check_eq('endgame.visible_victory_slots', host_endgame.get('visible_victory_slots'), peer_endgame.get('visible_victory_slots'))

    # Positive check on EndGamePopUp winner & perspective labels.
    dead_ids = {d['entity_id'] for d in wire_deaths}
    team1_alive = any(
        s.get('team') == 'Team1' and sid not in dead_ids
        for sid, s in wire_state['soldiers'].items()
    )
    team2_alive = any(
        s.get('team') == 'Team2' and sid not in dead_ids
        for sid, s in wire_state['soldiers'].items()
    )
    expected_team_label = (
        'Team 1 Victory!' if (team1_alive and not team2_alive)
        else 'Team 2 Victory!' if (team2_alive and not team1_alive)
        else 'Tie!'
    )
    if host_endgame.get('team_label') != expected_team_label:
        divergences.append({
            'field': 'endgame.team_label_matches_wire_winner',
            'expected': expected_team_label,
            'observed': host_endgame.get('team_label'),
        })

    # Determine which role owns the winning team -> must see "YOU WON", loser must see "YOU lOST".
    winning_team = 'Team1' if expected_team_label == 'Team 1 Victory!' else 'Team2' if expected_team_label == 'Team 2 Victory!' else None
    if winning_team is not None:
        host_team = next((p['team'] for p in wire_state['players'].values() if p['role'] == 'host'), None)
        peer_team = next((p['team'] for p in wire_state['players'].values() if p['role'] == 'peer'), None)
        exp_host_self = 'YOU WON' if host_team == winning_team else 'YOU lOST'
        exp_peer_self = 'YOU WON' if peer_team == winning_team else 'YOU lOST'
        if host_endgame.get('self_label') != exp_host_self:
            divergences.append({'field': 'endgame.self_label.host', 'expected': exp_host_self, 'observed': host_endgame.get('self_label')})
        if peer_endgame.get('self_label') != exp_peer_self:
            divergences.append({'field': 'endgame.self_label.peer', 'expected': exp_peer_self, 'observed': peer_endgame.get('self_label')})

    vis_slots = host_endgame.get('visible_victory_slots') or []
    if len(vis_slots) != 1:
        divergences.append({'field': 'endgame.visible_victory_slot_count', 'expected': 1, 'observed': len(vis_slots)})
    elif not all(isinstance(c, str) and c for c in vis_slots[0].get('cosmetics') or []):
        divergences.append({'field': 'endgame.victory_slot_cosmetics_non_null', 'observed': vis_slots[0]})

    return {
        'ok': len(divergences) == 0,
        'divergence_count': len(divergences),
        'divergences': divergences,
        'turns': per_turn_summary,
        'endgame': {
            'popup_visible_host': host_endgame.get('popup_visible'),
            'popup_visible_peer': peer_endgame.get('popup_visible'),
            'team_label': host_endgame.get('team_label'),
            'self_label_host': host_endgame.get('self_label'),
            'self_label_peer': peer_endgame.get('self_label'),
            'visible_victory_slots': host_endgame.get('visible_victory_slots'),
        },
    }
