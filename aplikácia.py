# -*- coding: utf-8 -*-
"""
3D SACH proti Stockfishu  (Ursina 8.3.0 + python-chess)

Subory musia byt v jednom priecinku s tymto skriptom:
  stockfish_windows.exe, stockfish_mac, stockfish_linux,
  šachovnica.glb, pešiak.glb, veža.glb, kôň.glb, strelec.glb, dáma.glb, kráľ.glb

Ovladanie:  lavy klik = vyber/tah,  pravy klik + tahanie = otacanie,
            koliesko = priblizenie,  stredne tlacidlo + tahanie = posun.
"""
import os
import math
import atexit
import queue
import threading
import unicodedata
import platform

import chess
import chess.engine
from panda3d.core import Filename, loadPrcFileData, TransparencyAttrib, AntialiasAttrib, SamplerState

# vyhladzovanie hran (musi byt pred vytvorenim okna)
loadPrcFileData('', 'framebuffer-multisample 1\nmultisamples 4\nsync-video 1\n')

from ursina import *  # noqa: E402,F401,F403

# =====================================================================
#  KONFIGURACIA
# =====================================================================
BASE = os.path.dirname(os.path.abspath(__file__))

_system = platform.system()
if _system == 'Windows':
    _sf_name = 'stockfish_windows.exe'
elif _system == 'Darwin':
    _sf_name = 'stockfish_mac'
else:
    _sf_name = 'stockfish_linux'

STOCKFISH_PATH = os.path.join(BASE, _sf_name)

# Automaticke povolenie spustenia pre macOS a Linux
if _system != 'Windows' and os.path.exists(STOCKFISH_PATH):
    os.chmod(STOCKFISH_PATH, 0o755)


POLICKO_V_MODELI = 0.0256            # sirka policka v sachovnica.glb
K = 1.0 / POLICKO_V_MODELI           # zvacsenie sveta: 1 policko = 1.0 jednotka
SQ = 1.0                             # sirka policka vo svete
TOP = 0.0203 * K                     # vyska horneho povrchu sachovnice
BOARD_Z = 0.004 * K                  # posun sachovnice na stred
BOARD_FLIP = False                   # ak by a1 nebolo tmave policko, daj True (otoci sachovnicu o 180 st.)

PIECE_SCALE = 0.82
PS = K * PIECE_SCALE                 # celkova mierka figurky

# meno suboru, ofset stredu figurky (x, y, z) pri mierke 1.0
PIECE_FILES = {
    chess.PAWN:   ('pešiak',  (0.01546, 0.0, 0.07093)),
    chess.ROOK:   ('veža',    (0.09270, 0.0, 0.09595)),
    chess.KNIGHT: ('kôň',     (0.06605, 0.0, 0.09264)),
    chess.BISHOP: ('strelec', (0.04291, 0.0, 0.09137)),
    chess.QUEEN:  ('dáma',    (0.01683, 0.0, 0.09631)),
    chess.KING:   ('kráľ',    (-0.00521, 0.0, 0.09401)),
}

# farby a vzhlad figuriek: (zakladna farba, sila lesku, ostrost lesku, rim svetlo, ambient)
LOOK_WHITE = ((0.93, 0.89, 0.80, 1.0), (0.45, 38.0, 0.18, 0.78))
LOOK_BLACK = ((0.085, 0.085, 0.10, 1.0), (0.95, 42.0, 0.40, 1.00))
LOOK_SELECTED = ((0.98, 0.52, 0.12, 1.0), (0.65, 38.0, 0.35, 0.90))
# =====================================================================
#  SHADERY (vlastne Blinn-Phong osvetlenie - nezavisle od materialu v .glb)
# =====================================================================
PIECE_VERT = '''
#version 140
uniform mat4 p3d_ModelViewProjectionMatrix;
uniform mat4 p3d_ModelMatrix;
in vec4 p3d_Vertex;
in vec3 p3d_Normal;
out vec3 w_normal;
out vec3 w_pos;
void main() {
    gl_Position = p3d_ModelViewProjectionMatrix * p3d_Vertex;
    w_pos = (p3d_ModelMatrix * p3d_Vertex).xyz;
    w_normal = mat3(p3d_ModelMatrix) * p3d_Normal;
}
'''

PIECE_FRAG = '''
#version 140
uniform vec4 base_color;
uniform vec4 look_params;   // x: sila lesku, y: ostrost lesku, z: rim svetlo, w: ambient
uniform vec3 cam_pos;
in vec3 w_normal;
in vec3 w_pos;
out vec4 fragColor;

void main() {
    vec3 N = normalize(w_normal);
    vec3 V = normalize(cam_pos - w_pos);
    vec3 up = vec3(0.0, 1.0, 0.0);

    vec3 L1 = normalize(vec3(-0.55, 0.85, -0.45));   // hlavne svetlo
    vec3 L2 = normalize(vec3(0.85, 0.35, -0.20));    // vypln
    vec3 L3 = normalize(vec3(0.10, 0.50, 0.90));     // protisvetlo

    float hemi = 0.5 + 0.5 * dot(N, up);
    vec3 ambient = mix(vec3(0.20, 0.18, 0.17), vec3(0.50, 0.52, 0.58), hemi) * look_params.w;

    float d1 = max(dot(N, L1), 0.0);
    float d2 = max(dot(N, L2), 0.0);
    float d3 = max(dot(N, L3), 0.0);
    vec3 diff = ambient
              + vec3(1.00, 0.96, 0.90) * d1 * 0.62
              + vec3(0.70, 0.80, 1.00) * d2 * 0.28
              + vec3(0.90, 0.90, 1.00) * d3 * 0.18;

    vec3 col = base_color.rgb * diff;

    vec3 H1 = normalize(L1 + V);
    vec3 H2 = normalize(L2 + V);
    float s1 = pow(max(dot(N, H1), 0.0), look_params.y);
    float s2 = pow(max(dot(N, H2), 0.0), look_params.y * 0.7);
    col += vec3(1.0, 0.97, 0.92) * s1 * look_params.x;
    col += vec3(0.8, 0.9, 1.0) * s2 * look_params.x * 0.4;

    float fres = pow(1.0 - max(dot(N, V), 0.0), 3.0);
    col += vec3(0.55, 0.65, 0.90) * fres * look_params.z;

    col = pow(clamp(col, 0.0, 1.0), vec3(0.78));
    fragColor = vec4(col, 1.0);
}
'''

BOARD_VERT = '''
#version 140
uniform mat4 p3d_ModelViewProjectionMatrix;
uniform mat4 p3d_ModelMatrix;
in vec4 p3d_Vertex;
in vec3 p3d_Normal;
in vec2 p3d_MultiTexCoord0;
out vec2 uv;
out vec3 w_normal;
out vec3 w_pos;
void main() {
    gl_Position = p3d_ModelViewProjectionMatrix * p3d_Vertex;
    uv = p3d_MultiTexCoord0;
    w_pos = (p3d_ModelMatrix * p3d_Vertex).xyz;
    w_normal = mat3(p3d_ModelMatrix) * p3d_Normal;
}
'''

BOARD_FRAG = '''
#version 140
uniform sampler2D p3d_Texture0;
uniform vec4 board_params;   // x: ma textura (1/0)
uniform vec3 cam_pos;
in vec2 uv;
in vec3 w_normal;
in vec3 w_pos;
out vec4 fragColor;

void main() {
    vec3 base = vec3(0.62, 0.57, 0.52);
    if (board_params.x > 0.5) {
        base = texture(p3d_Texture0, uv).rgb;
    }
    vec3 N = normalize(w_normal);
    vec3 V = normalize(cam_pos - w_pos);
    vec3 L1 = normalize(vec3(-0.55, 0.85, -0.45));
    vec3 L2 = normalize(vec3(0.85, 0.35, -0.20));
    float hemi = 0.5 + 0.5 * N.y;
    float amb = mix(0.32, 0.55, hemi);
    float d1 = max(dot(N, L1), 0.0);
    float d2 = max(dot(N, L2), 0.0);
    vec3 col = base * (amb + d1 * 0.42 + d2 * 0.12);

    vec3 H = normalize(L1 + V);
    col += vec3(1.0) * pow(max(dot(N, H), 0.0), 70.0) * 0.22;   // leskly mramor

    col = pow(clamp(col, 0.0, 1.0), vec3(1.0 / 2.2));   // textura je sRGB -> gamma
    fragColor = vec4(col, 1.0);
}
'''

# =====================================================================
#  APLIKACIA, OKNO, POZADIE
# =====================================================================
app = Ursina(title='3D Sach - Stockfish', borderless=False, development_mode=False)
render.setAntialias(AntialiasAttrib.MAuto)
try:
    window.fps_counter.enabled = False
except Exception:
    pass

Text.default_resolution = 1080 * Text.size
BG = color.hex('#161a26')


def nastav_pozadie():
    try:
        window.color = BG
    except Exception:
        pass
    try:
        base.setBackgroundColor(BG[0], BG[1], BG[2])
    except Exception:
        pass


nastav_pozadie()
invoke(nastav_pozadie, delay=0.2)


def priehladne(e):
    e.setTransparency(TransparencyAttrib.M_alpha)
    e.setDepthOffset(2)   # vyhra nad plochami v rovnakej vyske


def ascii_text(s):
    s = unicodedata.normalize('NFKD', s or '')
    return ''.join(c for c in s if ord(c) < 128).strip()


# =====================================================================
#  NACITANIE MODELOV
# =====================================================================
def najdi_subor(meno):
    ciel = unicodedata.normalize('NFC', meno + '.glb').lower()
    try:
        for f in os.listdir(BASE):
            if unicodedata.normalize('NFC', f).lower() == ciel:
                return os.path.join(BASE, f)
    except OSError:
        pass
    return None


def nacitaj_model(meno):
    cesta = najdi_subor(meno)
    if not cesta:
        print('[VAROVANIE] Chyba subor %s.glb v %s' % (meno, BASE))
        return None
    fn = Filename.fromOsSpecific(cesta)
    for pokus in range(2):
        try:
            node = loader.loadModel(fn, noCache=True)
            if node is not None and not node.isEmpty() and node.getNumChildren() > 0:
                return node
        except Exception as ex:
            print('[VAROVANIE] loadModel zlyhal pre %s: %s' % (meno, ex))
        if pokus == 0:
            try:
                import gltf
                gltf.patch_loader(loader)
            except Exception:
                break
    print('[VAROVANIE] Model %s sa nepodarilo nacitat, pouzijem nahradu.' % meno)
    return None


piece_shader = Shader(name='piece_shader', language=Shader.GLSL,
                      vertex=PIECE_VERT, fragment=PIECE_FRAG)
board_shader = Shader(name='board_shader', language=Shader.GLSL,
                      vertex=BOARD_VERT, fragment=BOARD_FRAG)

TEMPLATES = {}   # typ figurky -> (NodePath alebo None, stred (x, spodok, z), vyska hitboxu)
for typ, (meno, ofs) in PIECE_FILES.items():
    tpl = nacitaj_model(meno)
    TEMPLATES[typ] = (tpl, (0.0, 0.0, 0.0), 1.3)

MERANIE = {}   # typ figurky -> (stred (x, spodok, z), vyska) - meria sa pri prvom vytvoreni figurky

board_tpl = nacitaj_model('šachovnica')
if board_tpl is not None:
    for _t in board_tpl.findAllTextures():
        _t.setMinfilter(SamplerState.FT_linear_mipmap_linear)
        _t.setMagfilter(SamplerState.FT_linear)
        _t.setAnisotropicDegree(8)

# =====================================================================
#  SCENA: stol, sachovnica, policka
# =====================================================================


def square_pos(sq, y=0.0):
    return Vec3((chess.square_file(sq) - 3.5) * SQ, y, (chess.square_rank(sq) - 3.5) * SQ)


stol = Entity(model='plane', scale=(70, 1, 70), y=-0.03, color=color.hex('#232840'))

if board_tpl is not None:
    board_ent = Entity(position=(0, 0, -BOARD_Z if BOARD_FLIP else BOARD_Z), scale=K)
    if BOARD_FLIP:
        board_ent.rotation_y = 180
    board_tpl.copyTo(board_ent)
    board_ent.shader = board_shader
    ma_tex = board_tpl.findAllTextures().getNumTextures() > 0
    board_ent.set_shader_input('board_params', Vec4(1.0 if ma_tex else 0.0, 0, 0, 0))

    b_bounds = board_ent.getTightBounds(render)
    if b_bounds:
        TOP = b_bounds[1].y
else:
    # nahradna procedurálna sachovnica
    for _sq in chess.SQUARES:
        svetle = (chess.square_file(_sq) + chess.square_rank(_sq)) % 2 == 1
        Entity(model='cube', position=square_pos(_sq, TOP - 0.1), scale=(SQ, 0.2, SQ),
               color=color.hex('#e8d9b5' if svetle else '#8a5a3c'))

# neviditelne klikatelne dosky na kazdom policku + zvyraznenia
overlays = {}
dots = {}
for _sq in chess.SQUARES:
    slab = Entity(model='cube', position=square_pos(_sq, TOP), scale=(SQ, 0.06, SQ), collider='box')
    slab.model.hide()
    slab.sq = _sq

    ov = Entity(model='plane', position=square_pos(_sq, TOP + 0.035), scale=(SQ * 0.98, 1, SQ * 0.98),
                visible=False, double_sided=True)
    priehladne(ov)
    overlays[_sq] = ov

    dt = Entity(model='circle', rotation_x=90, position=square_pos(_sq, TOP + 0.045),
                scale=SQ * 0.34, color=color.Color(1.00, 0.55, 0.08, 0.90), visible=False, double_sided=True)
    priehladne(dt)
    dots[_sq] = dt

C_SEL = color.Color(0.95, 0.50, 0.10, 0.55)
C_CAP = color.Color(0.90, 0.25, 0.25, 0.55)
C_LAST = color.Color(0.95, 0.80, 0.25, 0.38)
C_CHECK = color.Color(1.00, 0.10, 0.10, 0.70)

# =====================================================================
#  KAMERA
# =====================================================================
ec = EditorCamera(rotation_speed=160)
ec.hotkeys = {'toggle_orthographic': 'ctrl+alt+shift+p', 'focus': 'ctrl+alt+shift+f',
              'reset_center': 'ctrl+alt+shift+r'}   # aby pisanie mena nehybalo kamerou
ec.position = (0, TOP, 0)
ec.rotation_x = 50
camera.z = -13
camera.editor_position = camera.position
camera.fov = 45
ec.target_z = -13

# =====================================================================
#  STAV HRY
# =====================================================================
board = chess.Board()
pieces = {}            # policko -> holder Entity
tweens = []
selected = None
targets = {}           # cielove policko -> chess.Move
last_move = None
state = 'menu'         # 'menu' / 'playing' / 'over'
game_id = 0
player_name = 'Hrac'
level = 8
engine = None
ai_busy = False
ai_queue = queue.Queue()


def zavri_engine():
    global engine
    try:
        if engine is not None:
            engine.quit()
    except Exception:
        try:
            engine.close()
        except Exception:
            pass
    engine = None


atexit.register(zavri_engine)


# =====================================================================
#  FIGURKY
# =====================================================================
def vytvor_figurku(piece, sq):
    farba, mat = LOOK_WHITE if piece.color == chess.WHITE else LOOK_BLACK
    tpl, ofs, vyska = TEMPLATES[piece.piece_type]

    holder = Entity(position=square_pos(sq, TOP))
    if piece.color == chess.BLACK:
        holder.rotation_y = 180

    body = Entity(parent=holder)
    if tpl is not None:
        body.scale = PS
        inst = tpl.copyTo(body)
        typ = piece.piece_type
        if typ not in MERANIE:
            # rozmery v lokalnom systeme 'body' (Ursina: x doprava, y hore, z dopredu)
            b = inst.getTightBounds(body)
            if b:
                stred = ((b[0].x + b[1].x) / 2.0, b[0].y, (b[0].z + b[1].z) / 2.0)
                MERANIE[typ] = (stred, max(0.6, (b[1].y - b[0].y) * PS))
                print('[INFO] %s: stred x=%.5f z=%.5f, spodok y=%.5f, vyska=%.5f'
                      % (PIECE_FILES[typ][0], stred[0], stred[2], stred[1], b[1].y - b[0].y))
            else:
                MERANIE[typ] = ((0.0, 0.0, 0.0), 1.3)
        ofs, vyska = MERANIE[typ]
        body.position = Vec3(-ofs[0] * PS, -ofs[1] * PS, -ofs[2] * PS)
    else:
        body.model = 'sphere'
        body.scale = (0.55, 0.9, 0.55)
        body.y = 0.45
    body.shader = piece_shader
    body.set_shader_input('base_color', Vec4(*farba))
    body.set_shader_input('look_params', Vec4(*mat))

    # ulozenie referencie na telo a povodny vzhlad pre zvyraznenie
    holder.body = body
    holder.base_look = (farba, mat)

    # jednoduchy tien pod figurkou
    tien = Entity(parent=holder, model='circle', rotation_x=90, y=0.03, scale=SQ * 0.80,
                  color=color.Color(0, 0, 0, 0.38), double_sided=True)
    priehladne(tien)

    # neviditelny hitbox (figurky samotne kolizie nemaju, hitbox vie, na ktorom je policku)
    hit = Entity(parent=holder, model='cube', scale=(SQ * 0.70, vyska, SQ * 0.70), y=vyska / 2, collider='box')
    hit.model.hide()
    hit.sq = sq
    holder.hit = hit
    return holder


def spawn_figurky():
    for e in list(pieces.values()):
        destroy(e)
    pieces.clear()
    for sq in chess.SQUARES:
        p = board.piece_at(sq)
        if p:
            pieces[sq] = vytvor_figurku(p, sq)


def pohni_entitu(ent, ciel, dur=0.55, lift=0.9, done=None):
    tweens.append({'e': ent, 'a': (ent.x, ent.y, ent.z), 'b': (ciel.x, ciel.y, ciel.z),
                   't': 0.0, 'd': dur, 'lift': lift, 'done': done})


def odstran_obeta(ent, oneskorenie):
    try:
        ent.hit.collider = None
    except Exception:
        pass
    ent.animate_scale(0.01, duration=0.25, delay=oneskorenie)
    destroy(ent, delay=oneskorenie + 0.3)


# =====================================================================
#  TAH
# =====================================================================
def play_move(move):
    global last_move
    gid = game_id
    frm, to = move.from_square, move.to_square
    piece = board.piece_at(frm)
    san = board.san(move)
    kto = player_name if piece.color == chess.WHITE else 'Stockfish'
    je_ep = board.is_en_passant(move)
    je_rosada = board.is_castling(move)

    cap_sq = None
    if je_ep:
        cap_sq = chess.square(chess.square_file(to), chess.square_rank(frm))
    elif board.piece_at(to):
        cap_sq = to

    board.push(move)
    last_move = move

    ent = pieces.pop(frm)
    if cap_sq is not None and cap_sq in pieces:
        odstran_obeta(pieces.pop(cap_sq), 0.30)
    pieces[to] = ent
    ent.hit.sq = to

    done = None
    if move.promotion:
        def done(s=to, farba=piece.color, typ=move.promotion, g=gid):
            if g != game_id:
                return
            stary = pieces.get(s)
            if stary:
                destroy(stary)
            pieces[s] = vytvor_figurku(chess.Piece(typ, farba), s)
    pohni_entitu(ent, square_pos(to, TOP), done=done)

    if je_rosada:
        rank = chess.square_rank(frm)
        if chess.square_file(to) == 6:
            rf, rt = 7, 5
        else:
            rf, rt = 0, 3
        rook = pieces.pop(chess.square(rf, rank))
        novy = chess.square(rt, rank)
        pieces[novy] = rook
        rook.hit.sq = novy
        pohni_entitu(rook, square_pos(novy, TOP), lift=0.5)

    move_txt.text = 'Posledny tah: %s %s' % (kto, san)
    po_tahu()


def po_tahu():
    global state
    if board.is_game_over():
        state = 'over'
    refresh_highlights()
    update_status()


def najdi_tah(frm, to):
    kandidati = [m for m in board.legal_moves if m.from_square == frm and m.to_square == to]
    if not kandidati:
        return None
    for m in kandidati:
        if m.promotion == chess.QUEEN:
            return m
    return kandidati[0]


# =====================================================================
#  ZVYRAZNENIA A STAV
# =====================================================================
def zobraz(sq, c):
    overlays[sq].color = c
    overlays[sq].visible = True


def refresh_highlights():
    zanimovane = [tw['e'] for tw in tweens]
    for sq, ent in pieces.items():
        if ent not in zanimovane:
            ent.y = TOP + (0.30 if sq == selected else 0.0)
        # zmena farby vybranej figurky na oranzovu / navrat na povodnu
        if hasattr(ent, 'body') and hasattr(ent, 'base_look'):
            farba, mat = LOOK_SELECTED if sq == selected else ent.base_look
            ent.body.set_shader_input('base_color', Vec4(*farba))
            ent.body.set_shader_input('look_params', Vec4(*mat))

    for sq in chess.SQUARES:
        overlays[sq].visible = False
        dots[sq].visible = False
    if last_move is not None:
        zobraz(last_move.from_square, C_LAST)
        zobraz(last_move.to_square, C_LAST)
    if board.is_check():
        ksq = board.king(board.turn)
        if ksq is not None:
            zobraz(ksq, C_CHECK)
    if selected is not None:
        zobraz(selected, C_SEL)
        for t, m in targets.items():
            if board.is_capture(m):
                zobraz(t, C_CAP)
            else:
                dots[t].visible = True

def update_status():
    farba = color.white
    banner_text = ''
    if board.is_checkmate():
        if board.turn == chess.BLACK:
            banner_text = 'SACH-MAT!  Vyhral si, %s!' % player_name
        else:
            banner_text = 'SACH-MAT!  Vyhral Stockfish.'
        txt = banner_text
        farba = color.gold
    elif board.is_stalemate():
        txt = banner_text = 'PAT - remiza'
        farba = color.gold
    elif board.is_insufficient_material():
        txt = banner_text = 'Remiza - nedostatok materialu'
        farba = color.gold
    elif board.is_game_over():
        txt = banner_text = 'Remiza'
        farba = color.gold
    elif board.turn == chess.BLACK:
        txt = 'Stockfish premysla...' + ('   SACH!' if board.is_check() else '')
        farba = color.azure
    else:
        txt = 'Na tahu: %s' % player_name
        if board.is_check():
            txt += '   -   SACH!'
            farba = color.orange
    status_txt.text = txt
    status_txt.color = farba
    banner_txt.text = banner_text


# =====================================================================
#  KLIKANIE
# =====================================================================
def on_square(sq):
    global selected, targets
    if state != 'playing' or tweens or ai_busy or board.turn != chess.WHITE:
        return
    if selected is not None and sq in targets:
        move = targets[sq]
        selected = None
        targets = {}
        play_move(move)
        return
    p = board.piece_at(sq)
    if p and p.color == chess.WHITE:
        mozne_tahy = {}
        for m in board.legal_moves:
            if m.from_square == sq and m.to_square not in mozne_tahy:
                mozne_tahy[m.to_square] = najdi_tah(sq, m.to_square)
        # figurka sa vyberie a oranzovo zvyrazni len vtedy, ak ma aspon jeden legalny tah
        if mozne_tahy:
            selected = sq
            targets = mozne_tahy
        else:
            selected = None
            targets = {}
    else:
        selected = None
        targets = {}
    refresh_highlights()

def input(key):
    if key == 'left mouse down' and state == 'playing':
        e = mouse.hovered_entity
        if e is not None and hasattr(e, 'sq'):
            on_square(e.sq)


# =====================================================================
#  STOCKFISH (vlakno, aby hra nezamrzala)
# =====================================================================
def ensure_engine():
    global engine
    if engine is not None:
        return None
    if not os.path.isfile(STOCKFISH_PATH):
        return 'Nenasiel som stockfish_windows.exe v priecinku hry.'
    try:
        engine = chess.engine.SimpleEngine.popen_uci(STOCKFISH_PATH)
    except Exception as ex:
        engine = None
        return 'Stockfish sa nespustil: ' + ascii_text(str(ex))[:60]
    try:
        engine.configure({'Threads': max(1, min(4, os.cpu_count() or 1)), 'Hash': 128})
    except Exception:
        pass
    return None


def start_ai():
    global ai_busy
    ai_busy = True
    gid = game_id
    lvl = level
    pozicia = board.copy()
    cas = 0.35 + lvl * 0.06

    def worker():
        try:
            try:
                engine.configure({'Skill Level': lvl})
            except Exception:
                pass
            res = engine.play(pozicia, chess.engine.Limit(time=cas))
            ai_queue.put((gid, res.move, None))
        except Exception as ex:
            ai_queue.put((gid, None, str(ex)))

    threading.Thread(target=worker, daemon=True).start()
    update_status()


def spracuj_ai():
    global ai_busy
    try:
        gid, move, err = ai_queue.get_nowait()
    except queue.Empty:
        return
    ai_busy = False
    if gid != game_id or state != 'playing':
        return
    if err or move is None or move not in board.legal_moves:
        status_txt.text = 'Chyba Stockfishu: ' + ascii_text(err or 'neplatny tah')[:60]
        status_txt.color = color.red
        return
    play_move(move)


# =====================================================================
#  NOVA HRA / MENU
# =====================================================================
def new_game():
    global board, selected, targets, last_move, state, game_id, ai_busy
    game_id += 1
    board = chess.Board()
    tweens.clear()
    selected = None
    targets = {}
    last_move = None
    state = 'playing'
    spawn_figurky()
    move_txt.text = ''
    banner_txt.text = ''
    banner.enabled = False
    banner_txt.enabled = False
    info_txt.text = '%s (biele)  vs  Stockfish (cierne)   -   uroven AI: %d' % (player_name, level)
    refresh_highlights()
    update_status()


def start_game():
    global player_name
    player_name = ascii_text(name_field.text)[:14] or 'Hrac'
    chyba = ensure_engine()
    if chyba:
        menu_msg.text = chyba
        return
    menu_msg.text = ''
    name_field.active = False
    menu.enabled = False
    hud.enabled = True
    new_game()


def do_menu():
    global state
    state = 'menu'
    hud.enabled = False
    menu.enabled = True


def nastav_level(v):
    global level
    level = max(0, min(20, v))
    refresh_level_ui()


def popis_levelu(l):
    if l <= 3:
        return 'Zaciatocnik'
    if l <= 7:
        return 'Mierne pokrocily'
    if l <= 11:
        return 'Klubovy hrac'
    if l <= 15:
        return 'Pokrocily'
    if l <= 18:
        return 'Expert'
    return 'Majster (maximum)'


def refresh_level_ui():
    level_txt.text = 'Uroven Stockfishu: %d  -  %s' % (level, popis_levelu(level))
    for hodnota, b in preset_buttons:
        b.color = color.hex('#3a6ea5') if hodnota == level else color.hex('#2a3047')


# =====================================================================
#  UI: MENU
# =====================================================================
menu = Entity(parent=camera.ui)
Entity(parent=menu, model='quad', color=color.hex('#0f121b'), scale=(4, 3), z=3)
Entity(parent=menu, model='quad', color=color.hex('#1d2235'), scale=(.86, .98), z=2)

Text(parent=menu, text='3D SACH', origin=(0, 0), position=(0, .37), scale=3.4, color=color.gold)
Text(parent=menu, text='proti Stockfishu', origin=(0, 0), position=(0, .29), scale=1.3, color=color.light_gray)

Text(parent=menu, text='Meno hraca:', origin=(0, 0), position=(0, .19), scale=1.1, color=color.white)
name_field = InputField(parent=menu, default_value='Hrac', character_limit=14, position=(0, .125),
                        scale=(.5, .06))

level_txt = Text(parent=menu, text='', origin=(0, 0), position=(0, .02), scale=1.2, color=color.white)
Button(parent=menu, text='-', scale=(.06, .06), position=(-.36, .02), color=color.hex('#2a3047'),
       on_click=lambda: nastav_level(level - 1))
Button(parent=menu, text='+', scale=(.06, .06), position=(.36, .02), color=color.hex('#2a3047'),
       on_click=lambda: nastav_level(level + 1))

preset_buttons = []
for _i, (_nazov, _val) in enumerate([('Lahky', 2), ('Stredny', 8), ('Silny', 14), ('Expert', 18), ('Max', 20)]):
    _b = Button(parent=menu, text=_nazov, scale=(.14, .055), position=(-.32 + _i * .16, -.07),
                color=color.hex('#2a3047'), on_click=(lambda v=_val: nastav_level(v)))
    preset_buttons.append((_val, _b))

Button(parent=menu, text='HRAT', scale=(.36, .09), position=(0, -.22), color=color.hex('#2e9d57'),
       on_click=start_game)
menu_msg = Text(parent=menu, text='', origin=(0, 0), position=(0, -.32), scale=1.0, color=color.salmon)
Text(parent=menu, text='Hras za biele, Stockfish hra za cierne.', origin=(0, 0), position=(0, -.39),
     scale=.9, color=color.gray)
refresh_level_ui()

# =====================================================================
#  UI: HUD
# =====================================================================
hud = Entity(parent=camera.ui, enabled=False)
status_txt = Text(parent=hud, text='', origin=(0, 0), position=(0, .455), scale=1.7, color=color.white)
info_txt = Text(parent=hud, text='', origin=(-.5, .5), position=(-.87, .49), scale=.95, color=color.light_gray)
move_txt = Text(parent=hud, text='', origin=(-.5, -.5), position=(-.87, -.47), scale=1.0, color=color.light_gray)
Text(parent=hud, text='Pravy klik + tahanie = otacanie   |   koliesko = priblizenie',
     origin=(.5, -.5), position=(.87, -.47), scale=.8, color=color.gray)

Button(parent=hud, text='Nova hra', scale=(.18, .05), position=(.77, .44), color=color.hex('#3a6ea5'),
       on_click=new_game)
Button(parent=hud, text='Menu', scale=(.18, .05), position=(.77, .37), color=color.hex('#2a3047'),
       on_click=do_menu)

banner = Entity(parent=hud, model='quad', color=color.Color(0, 0, 0, 0.70), scale=(1.15, .22), y=.04, z=-.1,
                enabled=False)
priehladne(banner)
banner_txt = Text(parent=hud, text='', origin=(0, 0), position=(0, .04, -.2), scale=2.4, color=color.gold,
                  enabled=False)


# =====================================================================
#  HLAVNA SLUCKA
# =====================================================================
def update():
    render.setShaderInput('cam_pos', camera.getPos(render))

    # obmedzenie kamery (aby sa nedalo ist pod sachovnicu)
    ec.rotation_x = max(8, min(88, ec.rotation_x))
    camera.z = max(-32, min(-4, camera.z))
    ec.target_z = max(-32, min(-4, ec.target_z))

    # animacie ťahov
    for tw in tweens[:]:
        tw['t'] += time.dt
        k = min(tw['t'] / tw['d'], 1.0)
        e = k * k * (3 - 2 * k)
        ax, ay, az = tw['a']
        bx, by, bz = tw['b']
        ent = tw['e']
        ent.x = ax + (bx - ax) * e
        ent.z = az + (bz - az) * e
        ent.y = ay + (by - ay) * e + tw['lift'] * math.sin(math.pi * k)
        if k >= 1.0:
            tweens.remove(tw)
            ent.position = Vec3(bx, by, bz)
            if tw['done']:
                tw['done']()

    if state in ('playing', 'over'):
        spracuj_ai()

    if state == 'playing' and not tweens and not ai_busy and board.turn == chess.BLACK \
            and not board.is_game_over():
        start_ai()

    if state == 'over' and not tweens and not banner.enabled and banner_txt.text:
        banner.enabled = True
        banner_txt.enabled = True


app.run()
