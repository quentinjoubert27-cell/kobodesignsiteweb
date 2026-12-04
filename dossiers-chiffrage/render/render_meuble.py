"""Rendus 3D du dossier client Kōbō, à partir du JSON exporté du configurateur.

Ne réutilise PAS le rendu du configurateur : le meuble est reconstruit depuis `technical_spec` (mm)
dans Blender (Cycles) pour obtenir les trois visuels du gabarit :
  img_demande  1200 x 1735  meuble contre un mur, sol clair, ombre douce
  img_ambiance 1600 x  867  meuble dans l'angle d'une pièce (parquet, murs)
  img_cotes    1050 x 2284  vue 3D cotée (L, H, P, hauteurs de portes, plinthe)

Usage :
  Blender -b -P render_meuble.py -- <export.json> <dossier_sortie> [--decor "Noyer"] [--plinthe 80]
          [--samples 96] [--scale 1.0] [--only demande,ambiance,cotes]
"""
import bpy, bmesh, json, sys, os, math, random, re
from mathutils import Vector
from bpy_extras.object_utils import world_to_camera_view

HERE = os.path.dirname(os.path.abspath(__file__))
# textures : dossier « assets » à côté du script (assistant installé au démarrage) sinon le dépôt du site
REPO = os.path.join(HERE, "..", "assets") if os.path.isdir(os.path.join(HERE, "..", "assets")) else os.path.abspath(os.path.join(HERE, "..", ".."))

# décors du configurateur -> texture (sens du fil : horizontal dans l'image)
DECORS = {
    "chêne": "img/BOISCHENE.jpg", "chene": "img/BOISCHENE.jpg",
    "noyer": "img/NOYER.jpg", "chêne foncé": "img/CHENEFONCE.jpg", "sapelli": "img/SAPELLI.jpg",
    "frêne blanchi": "textures/caisson/freneblanchi.jpg", "bois blanc": "textures/caisson/boisblanc.jpg",
    "marron": "textures/caisson/boismarron.png", "taupe": "textures/caisson/boistaupe.jpg",
    "noir charbon": "textures/caisson/noircharbon.jpg", "noir mat": "textures/caisson/noirmat.jpg",
    "vert forêt": "textures/caisson/vertforet.jpg", "vert sauge": "img/VERTSAUGE.jpg",
    "bleu nuit": "textures/caisson/boisbleunuit.jpg", "bordeaux": "textures/caisson/boisbordeaux.jpg",
    "terracotta": "textures/caisson/terracotta.jpg", "jaune pâle": "textures/caisson/jaunepal.jpg",
    "crème": "textures/caisson/creme.png", "gris perle": "textures/caisson/boisgrisperle.jpg",
    "gris ardoise": "img/GRISARDOISE.jpg", "brun rosé": "img/BRUNROSE.jpg",
    "blanc gris": "textures/mineral/blanc_gris.jpg", "blanc multicolore": "textures/mineral/blanc_multicouleurs.jpg", "noir": "textures/mineral/noir.jpg",
}
FLAT_COLORS = {"blanc": (0.80, 0.79, 0.77)}
# décors clairs : la scène est trop lumineuse pour eux (meuble blanc sur mur clair = image blanche) -> exposition réduite
LIGHT_DECORS = {"blanc gris", "blanc multicolore", "blanc", "bois blanc", "frêne blanchi", "frene blanchi", "crème", "creme", "jaune pâle", "jaune pale", "bois gris perle", "gris perle"}


def parse_args():
    a = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    opt = {"json": a[0], "out": a[1], "decor": None, "plinthe": 80, "samples": 48, "scale": 1.0,
           "only": "demande,ambiance,cotes"}
    i = 2
    while i < len(a):
        k = a[i].lstrip("-")
        opt[k] = a[i + 1]
        i += 2
    opt["plinthe"] = float(opt["plinthe"]); opt["samples"] = int(opt["samples"]); opt["scale"] = float(opt["scale"])
    return opt


# ───────────────────────────── lecture du JSON ─────────────────────────────
sys.path.insert(0, HERE)
from spec_loader import spec_from_elements, load_spec, count_raw, non_dessines, fond_rects
import formes as formes_mod


def decor_name(cfg, opt):
    if opt["decor"]:
        return opt["decor"]
    spec = cfg["_spec"]
    return ((cfg.get("meuble") or {}).get("matLabel") or cfg.get("matLabel") or (spec.get("materials") or {}).get("material_body") or cfg.get("mat") or "Chêne")


# ───────────────────────────── scène / matériaux ─────────────────────────────
def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def mat_wood(name, tex_path, color=None, rough=0.55):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = rough
    set_specular(bsdf, 0.3)
    if tex_path and os.path.exists(tex_path):
        # deux échelles de la même texture mélangées : casse la répétition visible du motif
        uvn = nt.nodes.new("ShaderNodeUVMap"); uvn.uv_map = "UV"
        image = bpy.data.images.load(tex_path)
        portrait = image.size[1] > image.size[0] * 1.2          # panneau entier, fil vertical dans l'image
        m["portrait"] = bool(portrait)
        def tex_node(scale, offset):
            mp = nt.nodes.new("ShaderNodeMapping")
            mp.inputs["Scale"].default_value = (scale, scale, 1)
            mp.inputs["Location"].default_value = (offset[0], offset[1], 0)
            nt.links.new(uvn.outputs["UV"], mp.inputs["Vector"])
            t = nt.nodes.new("ShaderNodeTexImage"); t.image = image; t.interpolation = "Smart"
            nt.links.new(mp.outputs["Vector"], t.inputs["Vector"])
            return t
        t1 = tex_node(1.0, (0, 0)); t2 = tex_node(1.0 if portrait else 0.43, (0.0, 0.0) if portrait else (0.31, 0.17))
        mix = nt.nodes.new("ShaderNodeMixRGB"); mix.inputs["Fac"].default_value = 0.5
        nt.links.new(t1.outputs["Color"], mix.inputs["Color1"]); nt.links.new(t2.outputs["Color"], mix.inputs["Color2"])
        nt.links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])
        bump = nt.nodes.new("ShaderNodeBump"); bump.inputs["Strength"].default_value = 0.08
        nt.links.new(mix.outputs["Color"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    else:
        bsdf.inputs["Base Color"].default_value = (*(color or (0.8, 0.8, 0.8)), 1)
    return m


def mat_plain(name, rgb, rough=0.9):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    b = m.node_tree.nodes["Principled BSDF"]
    b.inputs["Base Color"].default_value = (*rgb, 1)
    b.inputs["Roughness"].default_value = rough
    set_specular(b, 0.15)
    return m


def mat_parquet(name):
    """Parquet à lames : briques décalées + variation de teinte + veinage."""
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.42
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    brick = nt.nodes.new("ShaderNodeTexBrick")
    brick.offset = 0.35; brick.offset_frequency = 2
    brick.inputs["Scale"].default_value = 1.0
    brick.inputs["Mortar Size"].default_value = 0.003
    brick.inputs["Brick Width"].default_value = 1.1
    brick.inputs["Row Height"].default_value = 0.12
    brick.inputs["Color1"].default_value = (0.40, 0.26, 0.14, 1)
    brick.inputs["Color2"].default_value = (0.58, 0.40, 0.24, 1)
    brick.inputs["Mortar"].default_value = (0.25, 0.16, 0.08, 1)
    nt.links.new(mp.outputs["Vector"], brick.inputs["Vector"])
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 18
    noise.inputs["Detail"].default_value = 8
    mp2 = nt.nodes.new("ShaderNodeMapping")
    mp2.inputs["Scale"].default_value = (1, 14, 1)  # veines allongées dans le sens des lames
    nt.links.new(tc.outputs["Object"], mp2.inputs["Vector"])
    nt.links.new(mp2.outputs["Vector"], noise.inputs["Vector"])
    mix = nt.nodes.new("ShaderNodeMixRGB"); mix.blend_type = "MULTIPLY"; mix.inputs["Fac"].default_value = 0.45
    nt.links.new(brick.outputs["Color"], mix.inputs["Color1"])
    nt.links.new(noise.outputs["Color"], mix.inputs["Color2"])
    nt.links.new(mix.outputs["Color"], bsdf.inputs["Base Color"])
    return m


def add_box(name, x0, x1, y0, y1, z0, z1, mat, grain="v", rnd=None, pivot=None, rot_z=0.0):
    """Boîte alignée sur les axes, en mètres. y = profondeur depuis la façade. grain 'v' (vertical) ou 'h'."""
    sx, sy, sz = x1 - x0, y1 - y0, z1 - z0
    if min(sx, sy, sz) <= 0:
        return None
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x = x0 + (v.co.x + 0.5) * sx
        v.co.y = y0 + (v.co.y + 0.5) * sy
        v.co.z = z0 + (v.co.z + 0.5) * sz
    uv = bm.loops.layers.uv.new("UV")
    ox, oy = (rnd or random).random(), (rnd or random).random()
    tile = 0.55  # un motif de texture = 0,55 m
    for f in bm.faces:
        n = f.normal
        ax = max(range(3), key=lambda i: abs(n[i]))
        plane = [i for i in range(3) if i != ax]            # axes dans le plan de la face
        # fil : vertical = axe z (2), horizontal = axe x (0) ; l'image a le fil dans le sens de u
        g = 2 if grain == "v" else 0
        if g in plane:
            ua, va = g, [i for i in plane if i != g][0]
        else:
            ua, va = plane[0], plane[1]
        portrait = bool(mat.get("portrait"))
        for l in f.loops:
            c = l.vert.co
            if portrait:   # u = travers du fil (1,2 m), v = sens du fil (2,4 m)
                l[uv].uv = (c[va] / 1.2 + ox, c[ua] / 2.4 + oy)
            else:
                l[uv].uv = (c[ua] / tile + ox, c[va] / tile + oy)
    if pivot:
        for v in bm.verts:
            v.co.x -= pivot[0]; v.co.y -= pivot[1]
    bm.to_mesh(me); bm.free()
    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    if pivot:
        ob.location = (pivot[0], pivot[1], 0); ob.rotation_euler = (0, 0, rot_z)
    ob.data.materials.append(mat)
    # chanfrein très fin pour accrocher la lumière sur les arêtes
    bv = ob.modifiers.new("bevel", "BEVEL"); bv.width = 0.0008; bv.segments = 1
    return ob


def pente_haut(pe, W, H, x_):
    """Hauteur (mm) du dessus d'un caisson à pente de face, à l'abscisse x_ (mm, 0 = bord gauche) ; plat_cm = tronçon plat côté haut."""
    lo = max(100.0, min(float(pe["h_cm"]) * 10.0, H - 10.0)); pl = max(0.0, min(float(pe.get("plat_cm") or 0) * 10.0, W - 2.0)); L = W - pl
    if pe["bas"] == "droite":
        t = max(0.0, min(1.0, (x_ - pl) / L)); return H - (H - lo) * t
    t = max(0.0, min(1.0, x_ / L)); return lo + (H - lo) * t


def pente_coude(pe, W):
    pl = float(pe.get("plat_cm") or 0) * 10.0
    return None if pl <= 0 else (pl if pe["bas"] == "droite" else W - pl)


def add_prism(name, pts, vec, mat, grain="v", rnd=None):
    """Volume obtenu en extrudant un contour plan (points 3D en mètres) le long de `vec` (mètres). Sert aux formes libres."""
    me = bpy.data.meshes.new(name)
    bm = bmesh.new()
    bot = [bm.verts.new(p) for p in pts]
    top = [bm.verts.new((p[0] + vec[0], p[1] + vec[1], p[2] + vec[2])) for p in pts]
    n = len(pts)
    bm.faces.new(bot)
    bm.faces.new(list(reversed(top)))
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new([bot[i], bot[j], top[j], top[i]])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces[:])
    uv = bm.loops.layers.uv.new("UV")
    ox, oy = (rnd or random).random(), (rnd or random).random()
    tile = 0.55
    for f in bm.faces:
        nn = f.normal
        ax = max(range(3), key=lambda i: abs(nn[i]))
        plane = [i for i in range(3) if i != ax]
        g = 2 if grain == "v" else 0
        if g in plane:
            ua, va = g, [i for i in plane if i != g][0]
        else:
            ua, va = plane[0], plane[1]
        for l in f.loops:
            c = l.vert.co
            l[uv].uv = (c[ua] / tile + ox, c[va] / tile + oy)
    bm.to_mesh(me); bm.free()
    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    ob.data.materials.append(mat)
    bv = ob.modifiers.new("bevel", "BEVEL"); bv.width = 0.0008; bv.segments = 1
    return ob


def add_cyl(name, x0, x1, y, z, r, mat):
    bpy.ops.mesh.primitive_cylinder_add(radius=r, depth=x1 - x0, location=((x0 + x1) / 2, y, z), rotation=(0, math.pi / 2, 0))
    ob = bpy.context.active_object; ob.name = name
    ob.data.materials.append(mat)
    return ob


# ───────────────────────────── construction du meuble ─────────────────────────────
def hinge_sides(spec, ep):
    """Pour chaque porte, côté des charnières ('L' ou 'R') : un côté appuyé sur une joue ou un intercalaire.
    Règle : charnières côté extérieur du groupe de portes ; sinon le côté le mieux appuyé."""
    W = spec["overall_mm"]["width"]
    doors = spec.get("doors", [])
    seps = spec.get("separators", [])
    TOL = 16

    def cover(d, x):
        if x <= ep + TOL or x >= W - ep - TOL:
            return 1.0
        b, t = d["y_bottom_mm"], d["y_bottom_mm"] + d["height_mm"]
        sup = [(s_["y_bottom_mm"], s_["y_top_mm"]) for s_ in seps if abs((s_["x_left_mm"] + s_["x_right_mm"]) / 2 - x) <= TOL]
        segs = sorted([(max(b, lo - 5), min(t, hi + 5)) for lo, hi in sup if min(t, hi + 5) > max(b, lo - 5)])
        tot, cur = 0.0, -1e9
        for a, z in segs:
            a = max(a, cur)
            if z > a: tot += z - a; cur = z
        return min(1.0, tot / max(1, t - b))

    def neigh(d, side):
        for o in doors:
            if o is d or o.get("fixe"): continue   # comme le configurateur : une façade fixe ne compte pas comme voisine
            adj = abs(o["x_right_mm"] - d["x_left_mm"]) <= TOL if side == "L" else abs(o["x_left_mm"] - d["x_right_mm"]) <= TOL
            ov = min(o["y_bottom_mm"] + o["height_mm"], d["y_bottom_mm"] + d["height_mm"]) - max(o["y_bottom_mm"], d["y_bottom_mm"])
            if adj and ov > 10: return True
        return False

    out = []
    for d in doors:
        if d.get("hinge_explicit"):   # sens d'ouverture choisi par le client
            out.append("R" if d.get("door_opening") == "right" else "L"); continue
        cl, cr = cover(d, d["x_left_mm"]), cover(d, d["x_right_mm"])
        nl, nr = neigh(d, "L"), neigh(d, "R")
        if nl and not nr: side = "R"
        elif nr and not nl: side = "L"
        elif max(cl, cr) < 0.1: side = "L" if (d["x_left_mm"] + d["x_right_mm"]) / 2 < W / 2 else "R"   # aucun appui : position
        else: side = "R" if cr > cl else "L"   # même règle que le configurateur : égalité = charnières à gauche
        out.append(side)
    return out


# ───────────────────────────── salle de bain : plan de travail + vasque(s) ─────────────────────────────
PLAN_TEX = {
    "evok": "dekton/evok.jpg", "kedar": "dekton/kedar.jpg", "keena": "dekton/keena.jpg", "thala": "dekton/thala.jpg", "zira": "dekton/zira.jpg",
    "arden blue": "silestone/ardenblue.jpg", "blanc elysée": "silestone/blancelysee.jpg", "blanc elysee": "silestone/blancelysee.jpg",
    "eternal calacatta gold": "silestone/calacattagold.jpg", "chateau brown": "silestone/chateaubrown.jpg",
    "eternal marquina": "silestone/elmarquina.jpg", "jardin emerald": "silestone/jardinemerald.jpg", "linen cream": "silestone/linencream.jpg",
    "miami white": "silestone/miamiwhite.jpg", "white arabesque": "silestone/whitearabesque.jpg",
    "blanc gris": "mineral/blanc_gris.jpg", "blanc multicolore": "mineral/blanc_multicouleurs.jpg", "noir": "mineral/noir.jpg",
}


def add_sdb_top(cfg, objs, W, H_top, D, rnd):
    """Plan de travail (collé au mur, déborde devant) et vasque(s) posée(s), d'après plan{} et vasques{} du JSON. Ne bloque jamais le rendu."""
    plan = cfg.get("plan") or {}
    if not plan.get("L") or not plan.get("P"):
        return
    try:
        L, P = plan["L"] / 100.0, plan["P"] / 100.0
        ep = plan.get("Ep_cm") or (plan.get("Ep") if (plan.get("Ep") or 0) >= 1 else 0) or 4
        ep = ep / 100.0
        label = str(plan.get("matLabel") or "").strip().lower()
        tex = PLAN_TEX.get(label)
        pm = mat_wood("plan", os.path.join(REPO, "textures", tex) if tex else None, (0.78, 0.76, 0.72), 0.25)
        cx = W / 2 + ((plan.get("depassD_cm") or 0) - (plan.get("depassG_cm") or 0)) / 200.0   # plan décalé si débordements différents
        y1 = D                     # fond du plan contre le mur (comme le fond du meuble)
        y0 = D - P
        z0 = H_top
        o = add_box("plan", cx - L / 2, cx + L / 2, y0, y1, z0, z0 + ep, pm, "h", rnd)
        if o:
            objs.append(o)
        encastree = (cfg.get("vasques") or {}).get("pose") == "encastree"
        vas = cfg.get("vasques") or {}
        nb = vas.get("nb")
        nb = 1 if nb is None else int(nb)
        if nb <= 0:
            return
        vid = vas.get("id") or "v1"
        glb = os.path.join(REPO, "models", "vasque-%s.glb" % vid) if not str(vid).startswith("vasque") else os.path.join(REPO, "models", "%s.glb" % vid)
        if not os.path.exists(glb):
            print("vasque introuvable :", glb)
            return
        VW, VD = (vas.get("W") or 50) / 100.0, (vas.get("D") or 35) / 100.0
        pts = [(vas.get("vx") or 0.0, vas.get("vz") or 0.0)]
        if nb >= 2:
            pts.append((vas.get("vx2") or 0.0, vas.get("vz2") or 0.0))
        for k, (vx, vz) in enumerate(pts):
            before = set(bpy.data.objects)
            bpy.ops.import_scene.gltf(filepath=glb)
            new = [ob for ob in bpy.data.objects if ob not in before]
            meshes = [ob for ob in new if ob.type == "MESH"]
            if not meshes:
                continue
            root = bpy.data.objects.new("vasque_root_%d" % k, None)
            bpy.context.collection.objects.link(root)
            for ob in new:
                if ob.parent is None:
                    ob.parent = root
            bpy.context.view_layer.update()
            pts3 = [ob.matrix_world @ Vector(c) for ob in meshes for c in ob.bound_box]
            sx0 = max(v.x for v in pts3) - min(v.x for v in pts3)
            sy0 = max(v.y for v in pts3) - min(v.y for v in pts3)
            sz0 = max(v.z for v in pts3) - min(v.z for v in pts3)
            if min(sx0, sy0, sz0) <= 0:
                continue
            fx, fy = VW / sx0, VD / sy0
            fz = min(fx, fy)
            root.scale = (fx, fy, fz)
            bpy.context.view_layer.update()
            pts3 = [ob.matrix_world @ Vector(c) for ob in meshes for c in ob.bound_box]
            mnx, mxx = min(v.x for v in pts3), max(v.x for v in pts3)
            mny, mxy = min(v.y for v in pts3), max(v.y for v in pts3)
            mnz, mxz = min(v.z for v in pts3), max(v.z for v in pts3)
            h = mxz - mnz
            tx = cx + vx                       # vx : écart au centre du plan (m)
            ty = D - (vz + 0.75)               # vz : coordonnée monde, le mur est à -0.75
            tz = z0 + ep - (h - 0.10)          # à poser : la vasque dépasse du plan de 10 cm (même règle que le configurateur)
            if encastree:
                tz = z0 + ep - h + 0.01        # encastrée : le bord de la vasque affleure le plan, qui est découpé en dessous
                if o:
                    cut = add_box("decoupe_%d" % k, tx - VW / 2, tx + VW / 2, ty - VD / 2, ty + VD / 2, z0 - 0.01, z0 + ep + 0.01, pm, "h", rnd)
                    if cut:
                        md = o.modifiers.new("trou", "BOOLEAN"); md.operation = "DIFFERENCE"; md.object = cut; md.solver = "EXACT"
                        cut.hide_render = True; cut.hide_viewport = True
                        if cut in objs: objs.remove(cut)
            root.location = (tx - (mnx + mxx) / 2, ty - (mny + mxy) / 2, tz - mnz)
            for ob in meshes:
                ob.data.materials.clear()
                ob.data.materials.append(pm)
                objs.append(ob)
    except Exception as e:  # noqa
        print("plan/vasque non dessinés :", e)



def arc_pts(cx, cy, rad, a0, a1, n=18):
    return [(cx + rad * math.cos(math.radians(a0 + (a1 - a0) * i / n)), cy + rad * math.sin(math.radians(a0 + (a1 - a0) * i / n))) for i in range(n + 1)]


def bout_spec(spec, W, D, ep):
    """Bout arrondi ouvert d'un caisson d'extrémité (réglage réservé à l'équipe) : rayon (mm), angle (degrés) et côté, ou None."""
    b = spec.get("_bout")
    if not b or not b.get("cote"): return None
    r = min(float(b.get("mm") or 0) or float(D), D - 1.0, W - 2.0 * ep)
    deg = max(20.0, min(90.0, float(b.get("deg") or 90)))
    return {"r": r, "deg": deg, "side": -1 if b["cote"] == "gauche" else 1} if r >= 2 * ep else None


def bout_front_path(W, r, deg, front_y, inset=0.0):
    """Chemin (x, y) du bord avant d'un bout arrondi côté droit : arc de rayon r - inset sur `deg` degrés à partir du côté,
    puis droite tangente jusqu'à la ligne y = front_y. Retourne la liste de points, du côté vers la façade."""
    R = r - inset
    th = math.radians(deg)
    pts = arc_pts(W - r, r, R, 0, -deg)
    xe, ye = pts[-1]
    if deg < 90 - 1e-3:
        ln = (ye - front_y) / math.cos(th)
        pts.append((xe - ln * math.sin(th), front_y))
    return pts


def bout_plan(W, D, bo, x0, y_back, inset=0.0):
    """Contour (x, y) d'une pièce horizontale dont le coin avant extérieur est arrondi, façade au ras (y = 0) ; côté arrondi ouvert.
    x0 = bord non arrondi, y_back = fond de la pièce, y en mm depuis la façade."""
    side = bo["side"]
    xr = x0 if side > 0 else W - x0                    # on construit côté droit, puis on retourne pour un bout à gauche
    pts = [(xr, y_back), (W - inset, y_back), (W - inset, bo["r"])] + bout_front_path(W, bo["r"], bo["deg"], inset, inset=inset)[1:] + [(xr, inset)]
    cl = []   # pièce plus étroite que le coin arrondi : on coupe le contour au bord non arrondi (sinon l'arc dépasse de la cloison)
    for i_, a_ in enumerate(pts):
        b_ = pts[(i_ + 1) % len(pts)]; ia_ = a_[0] >= xr - 1e-6; ib_ = b_[0] >= xr - 1e-6
        if ia_: cl.append(a_)
        if ia_ != ib_: t_ = (xr - a_[0]) / (b_[0] - a_[0]); cl.append((xr, a_[1] + t_ * (b_[1] - a_[1])))
    return [(x if side > 0 else W - x, y) for x, y in cl]


def build_furniture(cfg, opt, open_state=False):
    mm = 0.001
    spec0 = cfg["_spec"]
    ep = spec0.get("panel_thickness_mm", 18)
    D = max([spec0["overall_mm"]["depth"]] + [sp_["overall_mm"]["depth"] for _, sp_ in cfg["_caissons"]])   # caissons de profondeurs différentes : fond aligné au mur, la plus grande profondeur sert de référence
    plinth = opt["plinthe"]
    fseules = bool((cfg.get("meuble") or {}).get("formes_seules"))
    if fseules and "plinthe" not in (cfg.get("rendu") or {}) and not opt.get("_plinthe_explicite"): plinth = 0   # formes libres : pas de plinthe sauf demande
    susp = float((cfg.get("meuble") or {}).get("suspendu_cm") or 0) * 10   # équipe : meuble décollé du sol, sans plinthe
    if susp > 0: plinth = susp
    pieds = float((cfg.get("meuble") or {}).get("pieds_cm") or 0) * 10   # pieds : meuble levé, 4 pieds par caisson posé au sol, pas de plinthe
    if pieds > 0 and not susp > 0: plinth = pieds
    if not susp > 0:   # pieds propres à chaque colonne : le meuble est levé de ceux du principal, les autres colonnes redescendent à leur propre hauteur (sans bas / ponts : au sol)
        for _x, _sp in cfg["_caissons"]:
            _own = 0 if (_sp.get("_sans_bas") or _sp.get("_col_sans_bas")) else (_sp.get("_pieds_mm") or _sp.get("_col_pieds_mm") or 0)
            _sp["_oy_mm"] = _sp.get("_oy_mm", 0) + _own - pieds
    if cfg.get("_panneau_seul"): plinth = 0
    z_off = plinth * mm
    name = decor_name(cfg, opt)
    key = name.strip().lower()
    tex = DECORS.get(key)
    if tex:
        wood = mat_wood("decor", os.path.join(REPO, tex))
    elif key in FLAT_COLORS:
        wood = mat_wood("decor", None, FLAT_COLORS[key], 0.6)
    else:
        wood = mat_wood("decor", os.path.join(REPO, "img/BOISCHENE.jpg"))
    rd = cfg.get("rendu") or {}          # options facultatives : portes blanches / à lames, intérieur blanc, plateau épais
    inside = mat_plain("interieur", (0.86, 0.85, 0.83) if rd.get("interieur") == "blanc" else (0.55, 0.53, 0.50), 0.7 if rd.get("interieur") == "blanc" else 0.85)
    fond_mat = inside if rd.get("interieur") == "blanc" else None   # fond du caisson : dans le décor du meuble (sauf intérieur blanc demandé), visible à l'ouverture des portes
    blanc = mat_wood("blanc", None, (0.88, 0.87, 0.85), 0.5)
    metal = mat_plain("metal", (0.60, 0.60, 0.62), 0.25)
    rnd = random.Random(7)
    objs = []

    oyc = [0]   # hauteur du bas du caisson en cours (caisson empilé sur un autre)

    def box(nm, ox, xl, xr, yb, yt, d0, d1, grain, mt=None):
        o = add_box(nm, (ox + xl) * mm, (ox + xr) * mm, d0 * mm, d1 * mm, (yb + oyc[0]) * mm + z_off, (yt + oyc[0]) * mm + z_off, mt or wood, grain, rnd)
        if o: objs.append(o)
        return o

    def louvre(ox, xl, xr, yb, yt, th, mt, pivot=None, rot=0.0):
        """Porte à lames : cadre (montants et traverses de 55 mm) et lames horizontales espacées."""
        fr = 55
        parts = [(xl, xl + fr, yb, yt), (xr - fr, xr, yb, yt), (xl + fr, xr - fr, yb, yb + fr), (xl + fr, xr - fr, yt - fr, yt)]
        y = yb + fr + 8
        while y + 26 <= yt - fr - 6:
            parts.append((xl + fr, xr - fr, y, y + 26)); y += 34
        for pi_, (a, b, c0, c1) in enumerate(parts):
            o = add_box("porte" if pi_ == 0 else "lame", (ox + a) * mm, (ox + b) * mm, 0, th * mm, (c0 + oyc[0]) * mm + z_off, (c1 + oyc[0]) * mm + z_off, mt, "h", rnd, pivot=pivot, rot_z=rot)
            if o: objs.append(o)

    Dmax = D
    pend = [None]
    def biais_caisson(n_, ox_, spec_):
        """Deux profondeurs (équipe) : le devant reste droit, le fond suit un mur en biais. Les pièces sont recoupées par le plan du fond ; le fond lui-même est décalé."""
        pl_, pr_ = spec_.get("_pl_mm"), spec_.get("_pr_mm")
        if not pl_ or not pr_ or abs(pl_ - pr_) < 0.5: return
        W_ = spec_["overall_mm"]["width"]; Dm_ = spec_["overall_mm"]["depth"]
        prof_ = lambda x_: pl_ + (pr_ - pl_) * min(1.0, max(0.0, (x_ - ox_ * mm) / (W_ * mm)))   # profondeur du fond à l'abscisse x (mm)
        for o_ in objs[n_:]:
            if o_.type != "MESH" or abs(o_.location.x) + abs(o_.location.y) + abs(o_.rotation_euler.z) > 1e-9: continue   # portes sur pivot : au devant, non concernées
            me_ = o_.data; fond_ = o_.name.startswith("fond"); ymax_ = max(v.co.y for v in me_.vertices)
            for v in me_.vertices:
                p_ = prof_(v.co.x) * mm
                if fond_: v.co.y -= (Dm_ * mm - p_)
                elif v.co.y > p_: v.co.y = min(p_, ymax_ - 0.002)
            me_.update()
    def fin_caisson():   # profondeur propre : tout ce qui vient d'être dessiné est reculé contre le mur
        if pend[0]:
            n_, dz_ = pend[0][0], pend[0][1]
            biais_caisson(n_, pend[0][2], pend[0][3])
            if dz_:
                for o_ in objs[n_:]: o_.location.y += dz_ * mm
            pend[0] = None
    for ox, spec in cfg["_caissons"]:
        fin_caisson()
        D = spec["overall_mm"]["depth"]; pend[0] = (len(objs), 0 if cfg.get("furniture_type") != "sdb" else Dmax - D, ox, spec)   # façades de tous les caissons alignées sur une ligne (on s'aligne sur le voisin, pas sur le mur) ; salle de bain : fond aligné
        oyc[0] = spec.get("_oy_mm", 0)
        W = spec["overall_mm"]["width"]; H = spec["overall_mm"]["height"]
        B = lambda nm, xl, xr, yb, yt, d0, d1, grain, mt=None: box(nm, ox, xl, xr, yb, yt, d0, d1, grain, mt)
        bo = bout_spec(spec, W, D, ep)
        for ap_ in spec.get("appareils", []):   # frigo, four… dans un compartiment : volume inox qui remplit la zone, poignée ou vitre noire devant
            k_ = ap_["kind"]; prof_ = {"frigo": 650, "congelateur": 650, "four": 560, "micro_ondes": 400, "lave_vaisselle": 600, "lave_linge": 600}.get(k_, 600)
            d1_ = D - 10; d0_ = max(40, d1_ - min(prof_, D - 70))
            xl_, xr_, yb_, yt_ = ap_["x_left_mm"] + 2, ap_["x_right_mm"] - 2, ap_["y_bottom_mm"] + 2, ap_["y_top_mm"] - 2
            hh_, ww_ = yt_ - yb_, xr_ - xl_
            if hh_ <= 0 or ww_ <= 0: continue
            inox_ = mat_plain("appareil_inox", (0.72, 0.74, 0.76), 0.35); noir_ = mat_plain("appareil_noir", (0.07, 0.08, 0.09), 0.25)
            B("appareil", xl_, xr_, yb_, yt_, d0_, d1_, "h", inox_)
            if k_ in ("four", "micro_ondes"): B("appareil_vitre", xl_ + ww_ * 0.12, xr_ - ww_ * 0.12, yb_ + hh_ * 0.2, yb_ + hh_ * 0.7, d0_ - 3, d0_, "h", noir_)
            elif k_ in ("lave_vaisselle", "lave_linge"): B("appareil_bandeau", xl_ + ww_ * 0.1, xr_ - ww_ * 0.1, yt_ - 70, yt_ - 40, d0_ - 3, d0_, "h", noir_)
            else: B("appareil_poignee", xr_ - 50, xr_ - 25, yb_ + hh_ * 0.45, yb_ + hh_ * 0.45 + min(500, hh_ * 0.35), d0_ - 25, d0_, "h", noir_)
        if bo:   # bout arrondi ouvert : plateaux et étagères au contour arrondi, pas de paroi, étagères ouvertes seulement
            fixes_bo = [d_ for d_ in spec.get("doors", []) if d_.get("fixe")]   # façades fixes : seules « portes » gardées sur un bout arrondi, elles épousent le contour
            spec = dict(spec); spec["doors"] = []; spec["drawers"] = []
            def prism(nm, pts2, zb, zt, grain, mt=None):
                p3 = [((ox + x) * mm, y * mm, (zb + oyc[0]) * mm + z_off) for x, y in pts2]
                o = add_prism(nm, p3, (0, 0, (zt - zb) * mm), mt or wood, grain, rnd)
                if o: objs.append(o)
            xs0 = ep if bo["side"] > 0 else W - ep          # bord intérieur du côté droit (non arrondi)
            (None if spec.get("_sans_bas") else prism("traverse_basse", bout_plan(W, D, bo, xs0, D), 0, ep, "h"))
            prism("traverse_haute", bout_plan(W, D, bo, xs0, D), H - ep, H, "h")
            inset_fx = max([d_.get("door_thickness_mm", ep) for d_ in fixes_bo if (d_["x_right_mm"] - 1 >= W - ep - 15 if bo["side"] > 0 else d_["x_left_mm"] + 1 <= ep + 15)] + [0])   # étagères en retrait derrière la façade fixe qui épouse le bout
            for d_ in fixes_bo:   # façade fixe sur bout arrondi : ruban vertical qui suit le bord avant (droite + arc), épaisseur 20 mm vers l'intérieur
                th_f = d_.get("door_thickness_mm", ep)
                xl_f, xr_f = d_["x_left_mm"] + 1, d_["x_right_mm"] - 1
                yb_f, yt_f = d_["y_bottom_mm"] + 1, d_["y_bottom_mm"] + d_["height_mm"] - 1
                if bo["side"] > 0: touche = xr_f >= W - ep - 15     # tolérance 1,5 cm : les cotes du configurateur sont arrondies au cm
                else: touche = xl_f <= ep + 15
                if not touche:
                    B("porte", xl_f, xr_f, yb_f, yt_f, 0, th_f, "v"); continue
                xo_f = xl_f if bo["side"] > 0 else W - xr_f          # bord non arrondi, côté droit (on construit à droite puis on retourne)
                pf = [q_ for q_ in bout_front_path(W, bo["r"], bo["deg"], 0.0) if q_[0] >= xo_f] + [(xo_f, 0.0)]
                poly = formes_mod.contour_ruban({"chemin": [list(q_) for q_ in pf], "ep": th_f, "sens": -1})
                if bo["side"] < 0: poly = [[W - x_, y_] for x_, y_ in poly]
                zo_f = z_off / mm + oyc[0]
                o_f = add_prism("porte", [((ox + x_) * mm, y_ * mm, (yb_f + zo_f) * mm) for x_, y_ in poly], (0, 0, (yt_f - yb_f) * mm), wood, "v", rnd)
                if o_f: objs.append(o_f)
        pe = spec.get("_pente")
        pe = pe if (pe and not bo and float(pe.get("h_cm") or 0) > 0 and pe.get("bas")) else None
        if pe:   # pente du dessus (équipe) : joues, dessus et fond reconstruits ; sinon dessin habituel
            lo = max(100.0, min(float(pe["h_cm"]) * 10.0, H - 10.0))
            zo_p = z_off / mm + oyc[0]
            def P3(x_, y_, z_): return ((ox + x_) * mm, y_ * mm, (z_ + zo_p) * mm)
            def prisme(nm, pts, vec, grain="h", mt=None):
                o_ = add_prism(nm, [P3(*q) for q in pts], (vec[0] * mm, vec[1] * mm, vec[2] * mm), mt or wood, grain, rnd)
                if o_: objs.append(o_)
            if pe["bas"] == "arriere":     # haut devant (H), bas au fond (lo) : côtés en trapèze, dessus incliné
                prisme("joue_gauche", [(0, 0, 0), (0, D, 0), (0, D, lo), (0, 0, H)], (ep, 0, 0), "v")
                prisme("joue_droite", [(W - ep, 0, 0), (W - ep, D, 0), (W - ep, D, lo), (W - ep, 0, H)], (ep, 0, 0), "v")
                prisme("traverse_haute", [(ep, 0, H - ep), (ep, 0, H), (ep, D, lo), (ep, D, lo - ep)], (W - 2 * ep, 0, 0), "h")
                if not spec.get("_sans_bas"): B("traverse_basse", ep, W - ep, 0, ep, 0, D, "h")
                if not spec.get("_sans_fond"): B("fond", 0, W, 0, lo, D - 8, D, "v", fond_mat)
            else:                          # pente de face : bas à gauche ou à droite
                hf = lambda x_: pente_haut(pe, W, H, x_)
                kx = pente_coude(pe, W)
                B("joue_gauche", 0, ep, 0, hf(0), 0, D, "v"); B("joue_droite", W - ep, W, 0, hf(W), 0, D, "v")
                xs = [ep] + ([kx] if kx and ep < kx < W - ep else []) + [W - ep]
                prisme("traverse_haute", [(x_, 0, hf(x_) - ep) for x_ in xs] + [(x_, 0, hf(x_)) for x_ in reversed(xs)], (0, D, 0), "h")
                if not spec.get("_sans_bas"): B("traverse_basse", ep, W - ep, 0, ep, 0, D, "h")
                xf = [0] + ([kx] if kx and 0 < kx < W else []) + [W]
                if not spec.get("_sans_fond"): prisme("fond", [(0, D - 8, 0), (W, D - 8, 0)] + [(x_, D - 8, hf(x_)) for x_ in reversed(xf)], (0, 8, 0), "v", fond_mat)
        for p in ([] if pe else spec.get("structural_panels", [])):
            t = p["type"]
            if bo and (t in ("traverse_haute", "traverse_basse") or t == ("joue_droite" if bo["side"] > 0 else "joue_gauche")):
                continue
            if t == "traverse_basse" and spec.get("_sans_bas"): continue   # sans bas : électroménager posé au sol
            if t == "fond":
                if spec.get("_sans_fond"): continue
                for xa_, xb_, ya_, yb_ in fond_rects(p):   # fond plein, ou découpé autour des zones ouvertes (équipe)
                    B("fond", xa_, xb_, ya_, yb_, D - (ep if spec.get("_dos_libre") else 8), D + (0.6 if spec.get("_dos_libre") else 0), "v", fond_mat)
            elif t.startswith("joue"):
                B(t, p["x_left_mm"], p["x_right_mm"], p["y_bottom_mm"], p["y_top_mm"], 0, D, "v")
            else:
                B(t, p["x_left_mm"], p["x_right_mm"], p["y_bottom_mm"], p["y_top_mm"], 0, D, "h")
        for s_ in spec.get("separators", []):
            yt_s = s_["y_top_mm"]
            _ps = spec.get("_pente")
            if _ps and _ps.get("bas") in ("gauche", "droite") and float(_ps.get("h_cm") or 0) > 0:   # pente : la cloison s'arrête sous le dessus incliné
                yt_s = min(yt_s, pente_haut(_ps, W, H, (s_["x_left_mm"] + s_["x_right_mm"]) / 2.0) - 2 * ep)
            if yt_s > s_["y_bottom_mm"] + 10:
                B("sep", s_["x_left_mm"], s_["x_right_mm"], s_["y_bottom_mm"], yt_s, 0, D - 8, "v")
        door_bays = [(d["x_left_mm"], d["x_right_mm"]) for d in spec.get("doors", [])]
        for s_ in spec.get("shelves", []):
            cx_ = (s_["x_left_mm"] + s_["x_right_mm"]) / 2
            sm_ = blanc if (rd.get("interieur") == "blanc" and any(a <= cx_ <= b for a, b in door_bays)) else None   # derrière une porte : étagère blanche
            atteint = bo and ((bo["side"] > 0 and s_["x_right_mm"] >= W - ep - 2) or (bo["side"] < 0 and s_["x_left_mm"] <= ep + 2))
            if atteint:
                x0 = s_["x_left_mm"] if bo["side"] > 0 else s_["x_right_mm"]
                prism("shelf", bout_plan(W, D, bo, x0, min(D - 8, 12 + s_.get("depth_mm", D - ep)), inset=inset_fx), s_["y_bottom_mm"], s_["y_top_mm"], "h", sm_)
            else:
                xl_, xr_ = s_["x_left_mm"], s_["x_right_mm"]
                _ps = spec.get("_pente")
                if _ps and _ps.get("bas") in ("gauche", "droite") and float(_ps.get("h_cm") or 0) > 0:   # pente : l'étagère s'arrête sous le dessus incliné
                    fx = lambda x_: pente_haut(_ps, W, H, x_) - ep - s_["y_top_mm"]
                    ha, ba = (xl_, xr_) if _ps["bas"] == "droite" else (xr_, xl_)
                    if fx(ba) < 0:
                        if fx(ha) < 0: continue
                        for _ in range(30):
                            m_ = (ha + ba) / 2.0
                            if fx(m_) >= 0: ha = m_
                            else: ba = m_
                        if _ps["bas"] == "droite": xr_ = ha
                        else: xl_ = ha
                    if xr_ - xl_ < 5: continue
                B("shelf", xl_, xr_, s_["y_bottom_mm"], s_["y_top_mm"], 12, min(D - 8, 12 + s_.get("depth_mm", D - ep)), "h", sm_)
        for b_ in spec.get("bars", []):
            o = add_cyl("tringle", (ox + b_["x_left_mm"]) * mm, (ox + b_["x_right_mm"]) * mm, 0.5 * D * mm, (b_["y_center_mm"] + oyc[0]) * mm + z_off, b_.get("diameter_mm", 28) * mm / 2, metal)
            objs.append(o)
        # façades encastrées, affleurant la face avant du caisson (jeu de 2 mm entre éléments)
        sides = hinge_sides(spec, ep) if open_state else []
        dlist = spec.get("doors", [])

        def pivot_x(d, side):
            return d["x_left_mm"] if side == "L" else d["x_right_mm"]

        def angle_for(di):
            """Ouverture réduite (80°) quand une autre porte, de l'autre côté du même panneau, pivote sur la même ligne :
            ouvertes en grand, elles se traverseraient."""
            d, sd = dlist[di], sides[di]
            for oi, o in enumerate(dlist):
                if oi == di or sides[oi] == sd: continue
                if abs(pivot_x(o, sides[oi]) - pivot_x(d, sd)) > 16: continue
                ov = min(o["y_bottom_mm"] + o["height_mm"], d["y_bottom_mm"] + d["height_mm"]) - max(o["y_bottom_mm"], d["y_bottom_mm"])
                if ov > 10: return 80
            return 98

        order_x = sorted(range(len(dlist)), key=lambda i: dlist[i]["x_left_mm"])
        remplissage = [False]
        for di, d in enumerate(spec.get("doors", [])):
            th = d.get("door_thickness_mm", ep)
            xl, xr = d["x_left_mm"] + 1, d["x_right_mm"] - 1
            yb, yt = d["y_bottom_mm"] + 1, d["y_bottom_mm"] + d["height_mm"] - 1
            st = (rd.get("portes") or {}).get(str(order_x.index(di)), {})      # style de la porte, de gauche à droite
            dm = blanc if st.get("decor") == "blanc" else wood
            # arche de façade (équipe) : le haut des portes qui touchent le haut du caisson suit un arc de cercle sur toute la largeur du caisson
            _a = spec.get("_arche_mm", 0)
            _n = spec.get("_niche")
            if not _a and _n and float(_n.get("bord_cm") or 0) < 5:   # niche arquée sans contour : les portes suivent l'arc de la niche
                _a = float(_n.get("fleche_cm") or 0) * 10.0 or W / 2.0
            fl = min(_a, W / 2.0, H - 40) if (yt + 1 >= H - ep - 6) else 0
            _pp = spec.get("_pente")
            slope = bool(_pp and not fl and _pp.get("bas") in ("gauche", "droite") and float(_pp.get("h_cm") or 0) > 0 and (yt + 1 >= H - ep - 6))   # pente de face : le haut de la porte suit la pente
            def sag(x_):
                R_ = (W * W / 4.0 + fl * fl) / (2.0 * fl)
                return math.sqrt(max(0.0, R_ * R_ - (x_ - W / 2.0) ** 2)) - (R_ - fl)
            def porte_arche(pivot=None, rot=0.0):
                """Contour dans le plan (x, z), épaisseur th le long de y ; pivote autour de `pivot` quand la porte est ouverte."""
                zo = z_off / mm + oyc[0]
                pts2 = [(xl, yb + zo), (xr, yb + zo)]
                if slope:   # haut en biais : même pente que le dessus du caisson
                    top_ = lambda x_: yt - (H - pente_haut(_pp, W, H, x_)) - 2.5 + zo
                    kx_ = pente_coude(_pp, W)
                    pts2 += [(xr, top_(xr))] + ([(kx_, top_(kx_))] if kx_ and xl < kx_ < xr else []) + [(xl, top_(xl))]
                else:
                  n_ = max(6, int(24 * (xr - xl) / W))
                  for i_ in range(n_ + 1):
                    x_ = xr - (xr - xl) * i_ / n_
                    pts2.append((x_, min(yt, yt - fl + sag(x_)) - 2.5 + zo))   # joint de 2,5 mm sous l arc
                def tr(x_, y_):
                    if pivot is None: return (ox + x_) * mm, y_ * mm
                    px_, py_ = pivot; dx_, dy_ = (ox + x_) * mm - px_, y_ * mm - py_
                    return px_ + dx_ * math.cos(rot) - dy_ * math.sin(rot), py_ + dx_ * math.sin(rot) + dy_ * math.cos(rot)
                P3 = []
                for x_, z_ in pts2:
                    a_, b_ = tr(x_, 0); P3.append((a_, b_, z_ * mm))
                a1, b1 = tr(xl, th); a0, b0 = tr(xl, 0)
                o_ = add_prism("porte", P3, (a1 - a0, b1 - b0, 0), dm, "v", rnd)
                if o_: objs.append(o_)
            if fl > 0 and not remplissage[0]:   # deux pièces de remplissage fixes dans les coins au-dessus de l'arc
                remplissage[0] = True
                zo = z_off / mm + oyc[0]
                for sd in (0, 1):
                    xs = ep if sd == 0 else W - ep
                    pts2 = [(xs, yt - fl + sag(xs))]
                    for i_ in range(1, 25):
                        x_ = xs + (W / 2.0 - xs) * i_ / 24.0
                        pts2.append((x_, yt - fl + sag(x_)))
                    pts2.append((xs, yt))
                    o_ = add_prism("remplissage", [((ox + x_) * mm, 0, (z_ + zo) * mm) for x_, z_ in pts2], (0, th * mm, 0), dm, "v", rnd)
                    if o_: objs.append(o_)
            if not open_state or d.get("fixe"):
                if st.get("lames"): louvre(ox, xl, xr, yb, yt, th, dm)
                elif fl > 0 or slope: porte_arche()
                else: B("porte", xl, xr, yb, yt, 0, th, "v", dm)
            else:  # charnières sur une joue ou un intercalaire (jamais dans le vide)
                left = sides[di] == "L"
                px = (ox + (xl if left else xr)) * mm
                rot = math.radians(-angle_for(di) if left else angle_for(di))
                if st.get("lames"): louvre(ox, xl, xr, yb, yt, th, dm, pivot=(px, 0), rot=rot)
                elif fl > 0 or slope: porte_arche(pivot=(px, 0), rot=rot)
                else:
                    o = add_box("porte", (ox + xl) * mm, (ox + xr) * mm, 0, th * mm, (yb + oyc[0]) * mm + z_off, (yt + oyc[0]) * mm + z_off, dm, "v", rnd,
                                pivot=(px, 0), rot_z=rot)
                    if o: objs.append(o)
        ni = spec.get("_niche")
        if ni:   # niche arquée : façade pleine = deux montants + une tête à dessous en arc, ouverture jusqu'en bas (même plan que les portes)
            th_n = 20
            nb = float(ni.get("bord_cm") or 0) * 10.0; nb = nb if nb >= 5 else 0.0; wh = W - 2 * nb   # bord 0 : pas de contour
            nf = float(ni.get("fleche_cm") or 0) * 10.0 or wh / 2.0
            nf = max(10.0, min(nf, wh / 2.0, H - nb - 10.0))
            Rn = (wh * wh / 4.0 + nf * nf) / (2.0 * nf); zo = z_off / mm + oyc[0]; ys = H - nb - nf
            if nb <= 0 and not remplissage[0]:   # sans contour : deux coins pleins au-dessus de l'arc (déjà posés si une porte arquée les a créés)
                for sd in (0, 1):
                    xs = 0.0 if sd == 0 else float(W)
                    cp = [(xs, H - nf)]
                    for i_ in range(1, 41):
                        x_ = xs + (W / 2.0 - xs) * i_ / 40.0
                        cp.append((x_, H - nf + math.sqrt(max(0.0, Rn * Rn - (x_ - W / 2.0) ** 2)) - (Rn - nf)))
                    cp.append((xs, H))
                    o_ = add_prism("niche_coin", [((ox + x_) * mm, -th_n * mm, (z_ + zo) * mm) for x_, z_ in cp], (0, th_n * mm, 0), wood, "v", rnd)
                    if o_: objs.append(o_)
            elif nb > 0:
                B("niche_montant", 0, nb, 0, H, -th_n, 0, "v"); B("niche_montant", W - nb, W, 0, H, -th_n, 0, "v")   # façade posée devant le caisson
                pts2 = [(nb, ys)]
                for i_ in range(1, 41):
                    x_ = nb + wh * i_ / 40.0
                    pts2.append((x_, ys + math.sqrt(max(0.0, Rn * Rn - (x_ - W / 2.0) ** 2)) - (Rn - nf)))
                pts2 += [(W - nb, ys), (W - nb, H), (nb, H)]
                # contour : de la naissance gauche, arc jusqu'à la naissance droite, puis le haut du cadre
                poly = [(nb, ys)] + pts2[1:-3] + [(W - nb, ys), (W - nb, H), (nb, H)]
                o_ = add_prism("niche_tete", [((ox + x_) * mm, -th_n * mm, (z_ + zo) * mm) for x_, z_ in poly], (0, th_n * mm, 0), wood, "v", rnd)
                if o_: objs.append(o_)
        for d in spec.get("drawers", []):
            th = d.get("drawer_face_thickness_mm", ep)
            xl, xr = d["x_left_mm"] + 1, d["x_right_mm"] - 1
            yb, yt = d["y_bottom_mm"] + 1, d["y_bottom_mm"] + d["height_mm"] - 1
            sortie = -min(200, D * 0.35) if open_state else 0     # tiroir sorti de 20 cm (assez pour le voir sans cacher les portes voisines)
            if d.get("encastre"): sortie += ep + 2               # encastré : en retrait, la porte se ferme devant
            if d.get("encastre") and open_state:                 # porte ouverte : son épaisseur dépasse du côté des charnières, le tiroir sorti s'en écarte (pas de traversée)
                for di_, o_ in enumerate(dlist):
                    if o_.get("fixe") or min(o_["y_bottom_mm"] + o_["height_mm"], d["y_bottom_mm"] + d["height_mm"]) - max(o_["y_bottom_mm"], d["y_bottom_mm"]) <= 10: continue
                    px_ = pivot_x(o_, sides[di_])
                    if abs(px_ - d["x_left_mm"]) <= 3: xl += ep + 3
                    elif abs(px_ - d["x_right_mm"]) <= 3: xr -= ep + 3
            B("tiroir", xl, xr, yb, yt, sortie, th + sortie, "h")
            # caisse du tiroir : fond + côtés + dos (ouverte sur le dessus)
            prof = min(D - 30, th + 450) - th
            c0, c1 = xl + 20, xr - 20
            y0, y1 = th + sortie, th + sortie + prof
            hb = d["y_bottom_mm"] + 20
            ht_ = max(60, d["height_mm"] - 70)
            B("tiroir_fond", c0, c1, hb, hb + 12, y0, y1, "h", inside)
            B("tiroir_cote_g", c0, c0 + 12, hb, hb + ht_, y0, y1, "h", inside)
            B("tiroir_cote_d", c1 - 12, c1, hb, hb + ht_, y0, y1, "h", inside)
            B("tiroir_dos", c0, c1, hb, hb + ht_, y1 - 12, y1, "h", inside)
    fin_caisson(); D = Dmax
    # formes libres (plaques et rubans) : dessinées telles quelles, calées contre la gauche et la façade
    fp = formes_mod.toutes_pieces(cfg)
    mats_decor = {}
    def mat_piece(dn):
        k_ = str(dn).strip().lower()
        if k_ not in mats_decor:
            if DECORS.get(k_): mats_decor[k_] = mat_wood("decor_" + k_, os.path.join(REPO, DECORS[k_]))
            elif k_ in FLAT_COLORS: mats_decor[k_] = mat_wood("decor_" + k_, None, FLAT_COLORS[k_], 0.6)
            else: mats_decor[k_] = wood
        return mats_decor[k_]
    if fp:
        lo, hi = formes_mod.bbox(fp)
        for pc in fp:
            if pc.get("visible") is False: continue
            pts, v = formes_mod.vecteur_extrusion(pc)
            P3 = [((q[0] - lo[0]) * mm, (q[1] - lo[1]) * mm, q[2] * mm + z_off) for q in pts]
            o = add_prism("forme|" + pc.get("nom", "pièce"), P3, (v[0] * mm, v[1] * mm, v[2] * mm), mat_piece(pc.get("decor")) if pc.get("decor") else wood, "v" if pc.get("cat") != "struct" or pc["type"] == "ruban" else "h", rnd)
            if o: objs.append(o)
    oyc[0] = 0
    for xl_, xr_, yt_, dp_ in cfg.get("_tablettes", []):   # étagères jusqu'au mur : posées contre le fond, un bout contre le meuble
        box("etagere_murale", 0, xl_, xr_, max(0, yt_ - ep), yt_, D - min(dp_, D), D, "h")
    Hm_ = max([sp["overall_mm"]["height"] + sp.get("_oy_mm", 0) for _, sp in cfg["_caissons"]] + [t_[2] for t_ in cfg.get("_tablettes", [])]) + 150
    for xl_, xr_ in cfg.get("_murs_tab", []):   # murs au bout des étagères (elles s'y fixent)
        o_ = add_box("mur_etagere", xl_ * mm, xr_ * mm, 0, (D + 60) * mm, 0, Hm_ * mm, mat_plain("mur_tab", (0.84, 0.82, 0.79), 0.95), "h", rnd)
        if o_: objs.append(o_)
    oyc[0] = 0
    n_cais = len(objs)
    for _t, xl_, xr_, yb_, yt_, pr_, ex_ in cfg.get("_muraux", []):   # étagères / intercalaires fixés au mur, sans caisson (équipe)
        if _t == "tete":   # tête de lit : panneau derrière le meuble, entre le meuble et le mur (le mur est reculé d'autant), matériau propre
            k_ = ((ex_ or {}).get("mat") or "").strip().lower(); tex_ = DECORS.get(k_)
            if tex_: mt_ = mat_wood("tete_de_lit", os.path.join(REPO, tex_))
            elif k_ in FLAT_COLORS: mt_ = mat_wood("tete_de_lit", None, FLAT_COLORS[k_], 0.6)
            else: mt_ = wood
            o_ = add_box("tete_de_lit", xl_ * mm, xr_ * mm, D * mm, (D + pr_) * mm, max(0, yb_) * mm, yt_ * mm, mt_, "h", rnd)
            if o_: objs.append(o_)
            continue
        if _t == "plan":   # plan de travail : au nu du fond, peut dépasser devant le meuble (pas de limite à la profondeur du caisson)
            k_ = ((ex_ or {}).get("mat") or "").strip().lower(); tex_ = DECORS.get(k_)   # matière propre au plan (sinon : celle du meuble)
            mt_ = mat_wood("plan_travail", os.path.join(REPO, tex_)) if tex_ else (mat_wood("plan_travail", None, FLAT_COLORS[k_], 0.6) if k_ in FLAT_COLORS else None)
            ar_ = (ex_ or {}).get("ar", 0)   # débord derrière (meuble non collé au mur)
            box("plan", 0, xl_, xr_, max(0, yb_), yt_, D - pr_ + ar_, D + ar_, "h", mt_); continue
        pr_ = min(pr_, D)
        if _t == "appareil":   # frigo, four… : volume inox posé au sol (hauteur du sol = yb_), plaqué au mur
            k_ = (ex_ or {}).get("kind"); hh_ = yt_ - yb_; ww_ = xr_ - xl_
            inox_ = mat_plain("appareil_inox", (0.72, 0.74, 0.76), 0.35); noir_ = mat_plain("appareil_noir", (0.07, 0.08, 0.09), 0.25)
            if (ex_ or {}).get("porte"):   # appareil encastré : porte pleine par-dessus, au nu des caissons
                box("appareil_porte", 0, xl_ + 2, xr_ - 2, yb_ - z_off / mm, yt_ - z_off / mm, 0, 20, "v", wood)
                objs.append(add_box("appareil_fond", xl_ * mm, xr_ * mm, max(D - pr_, 22) * mm, D * mm, yb_ * mm, yt_ * mm, inox_, "h", rnd))
                continue
            ap_ = [add_box("appareil", xl_ * mm, xr_ * mm, (D - pr_) * mm, D * mm, yb_ * mm, yt_ * mm, inox_, "h", rnd)]
            yf_ = (D - pr_ - 3) * mm
            if k_ in ("four", "micro_ondes"): ap_.append(add_box("appareil_vitre", (xl_ + ww_ * 0.12) * mm, (xr_ - ww_ * 0.12) * mm, yf_, (D - pr_) * mm, (yb_ + hh_ * 0.2) * mm, (yb_ + hh_ * 0.7) * mm, noir_, "h", rnd))
            elif k_ in ("lave_vaisselle", "lave_linge"): ap_.append(add_box("appareil_bandeau", (xl_ + ww_ * 0.1) * mm, (xr_ - ww_ * 0.1) * mm, yf_, (D - pr_) * mm, (yt_ - 70) * mm, (yt_ - 40) * mm, noir_, "h", rnd))
            else: ap_.append(add_box("appareil_poignee", (xr_ - 50) * mm, (xr_ - 25) * mm, (D - pr_ - 25) * mm, (D - pr_) * mm, (yb_ + hh_ * 0.45) * mm, (yb_ + hh_ * 0.45 + min(500, hh_ * 0.35)) * mm, noir_, "h", rnd))
            objs.extend(o_ for o_ in ap_ if o_)
            continue
        pr_ = min(pr_, D)
        if ex_ and ex_.get("arrondi"):   # étagère à coins avant arrondis : plaque extrudée sur son contour vu de dessus (x, profondeur)
            r_ = min(ex_["r"] or pr_, pr_, (xr_ - xl_) / 2.0)
            rl_ = r_ if ex_["arrondi"] in ("gauche", "deux") else 0.0
            rr_ = r_ if ex_["arrondi"] in ("droit", "deux") else 0.0
            yf_ = D - pr_   # bord avant (le mur est à y = D)
            pts_ = [(xl_, D), (xr_, D)]
            if rr_ > 0: pts_ += [(xr_ - rr_ + rr_ * math.cos(math.radians(a_)), yf_ + rr_ - rr_ * math.sin(math.radians(a_))) for a_ in range(0, 91, 6)]
            else: pts_.append((xr_, yf_))
            if rl_ > 0: pts_ += [(xl_ + rl_ + rl_ * math.cos(math.radians(a_)), yf_ + rl_ - rl_ * math.sin(math.radians(a_))) for a_ in range(90, 181, 6)]
            else: pts_.append((xl_, yf_))
            o_ = add_prism("mural", [(x * mm, y * mm, (max(0, yb_) + oyc[0]) * mm + z_off) for x, y in pts_], (0, 0, (yt_ - max(0, yb_)) * mm), wood, "h", rnd)
            if o_: objs.append(o_)
            continue
        box("mural", 0, xl_, xr_, max(0, yb_), yt_, D - pr_, D, "h" if _t == "etagere" else "v")   # collé au mur (le fond du caisson est à z = D)
    Wtot = max([ox + sp["overall_mm"]["width"] for ox, sp in cfg["_caissons"]] + ([hi[0] - lo[0]] if fp else []))
    x0t = min(ox for ox, _ in cfg["_caissons"])   # abscisse du meuble quand des étagères murales le décalent
    Htot = max([sp["overall_mm"]["height"] + sp.get("_oy_mm", 0) for _, sp in cfg["_caissons"]] + ([hi[2]] if fp else []))
    # plinthe continue : panneau de façade en retrait (≈ 30 mm), sans retour latéral, sur pieds
    au_sol = [(ox_, ox_ + sp_["overall_mm"]["width"]) for ox_, sp_ in cfg["_caissons"] if not sp_.get("_oy_mm", 0)]   # caissons posés au sol : la plinthe ne passe pas sous un caisson en hauteur
    if plinth > 0 and not susp > 0 and not pieds > 0 and au_sol:
        # bout arrondi à une extrémité : la plinthe s'arrête au début de la courbe et la suit (arc + droite tangente), en retrait de 30 mm
        ext = {1: None, -1: None}
        for ox_, sp_ in cfg["_caissons"]:
            b_ = bout_spec(sp_, sp_["overall_mm"]["width"], D, ep)
            if not b_: continue
            if b_["side"] > 0 and ox_ + sp_["overall_mm"]["width"] >= Wtot - 1: ext[1] = b_
            if b_["side"] < 0 and ox_ <= x0t + 1: ext[-1] = b_
        pl = {}
        for sd_, b_ in ext.items():
            if not b_ or b_["r"] - 30 - ep <= 0: continue
            path = bout_front_path(Wtot, b_["r"], b_["deg"], 30.0, inset=30.0)
            pl[sd_] = (path, path[-1][0])                      # chemin (côté droit) et abscisse où la plinthe droite se raccorde
        x_a = (x0t + Wtot - pl[-1][1]) if -1 in pl else min(a_ for a_, _ in au_sol) + ep
        x_b = pl[1][1] if 1 in pl else max(b_ for _, b_ in au_sol) - ep
        segs_, cur_ = [], x_a   # pas de plinthe devant un appareil qui touche le sol
        for ax_, bx_ in sorted((m_[1], m_[2]) for m_ in cfg.get("_muraux", []) if m_[0] == "appareil" and m_[3] <= 0):
            if bx_ <= cur_ or ax_ >= x_b: continue
            if ax_ > cur_: segs_.append((cur_, ax_))
            cur_ = max(cur_, bx_)
        if cur_ < x_b: segs_.append((cur_, x_b))
        for sa_, sb_ in segs_:
            objs.append(add_box("plinthe", sa_ * mm, sb_ * mm, 30 * mm, (30 + ep) * mm, 0, plinth * mm, wood, "h", rnd))
        if cfg.get("_libre") and not pl:   # meuble non collé au mur : plinthe sur les quatre côtés (derrière et retours latéraux, en retrait de 30 mm comme devant)
            objs.append(add_box("plinthe", x_a * mm, x_b * mm, (D - 30 - ep) * mm, (D - 30) * mm, 0, plinth * mm, wood, "h", rnd))
            for xa_, xb_ in ((x_a, x_a + ep), (x_b - ep, x_b)):
                objs.append(add_box("plinthe", xa_ * mm, xb_ * mm, (30 + ep) * mm, (D - 30 - ep) * mm, 0, plinth * mm, wood, "h", rnd))
        for sd_, (path, _) in pl.items():
            ch = path if sd_ > 0 else [(x0t + Wtot - x, y) for x, y in path]   # bout à gauche : symétrique par rapport au meuble (qui peut être décalé par des éléments muraux à gauche)
            poly = formes_mod.contour_ruban({"chemin": [list(q) for q in ch], "ep": ep, "sens": -1 if sd_ > 0 else 1})
            o = add_prism("plinthe", [(x * mm, y * mm, 0.0) for x, y in poly], (0, 0, plinth * mm), wood, "h", rnd)
            if o: objs.append(o)
    if not susp > 0:   # 4 pieds carrés par colonne qui en a
        pied_mat = mat_plain("pied", (0.12, 0.12, 0.12), 0.45)
        for ox_, sp_ in cfg["_caissons"]:
            ph_ = sp_.get("_pieds_mm") or 0
            if ph_ <= 0 or sp_.get("_sans_bas"): continue
            w_ = sp_["overall_mm"]["width"]; d_ = sp_["overall_mm"]["depth"]; a_ = 60; e_ = 44
            for xa in (a_, w_ - a_ - e_):
                for ya in (a_, d_ - a_ - e_):
                    objs.append(add_box("pied", (ox_ + xa) * mm, (ox_ + xa + e_) * mm, ya * mm, (ya + e_) * mm, 0, ph_ * mm, pied_mat, "v", rnd))
    top_h = (Htot + plinth) * mm
    if rd.get("plateau"):   # plateau épais en chêne, léger débord
        pt = float(rd["plateau"]) if not isinstance(rd["plateau"], bool) else 40.0
        objs.append(add_box("plateau", (x0t - 12) * mm, (Wtot + 12) * mm, -15 * mm, D * mm, top_h, top_h + pt * mm, wood, "h", rnd))
        top_h += pt * mm
    # le plan et la vasque ne sont pas dessinés avec le meuble : ils ont leurs propres images (render_parts)
    if cfg.get("_panneau_seul"):   # panneau seul : on retire le meuble, il ne reste que les éléments muraux
        for o_ in objs[:n_cais]:
            if o_ is not None: bpy.data.objects.remove(o_, do_unlink=True)
        objs = objs[n_cais:]
        Wtot = max(u_[2] for u_ in cfg.get("_muraux", [])); top_h = max(u_[4] for u_ in cfg.get("_muraux", [])) * mm
    ep_tete = max([u_[5] for u_ in cfg.get("_muraux", []) if u_[0] == "tete"] + [0])   # le mur recule de l'épaisseur de la plus épaisse tête de lit
    return objs, dict(W=max([Wtot] + [xr for _, xr in cfg.get("_murs_tab", [])] + [u_[2] for u_ in cfg.get("_muraux", [])]) * mm, H=max([top_h] + [u_[4] * mm for u_ in cfg.get("_muraux", []) if u_[0] == "tete"]), D=D * mm, Dw=(D + ep_tete) * mm, plinth=plinth, caissons=cfg["_caissons"])


# ───────────────────────────── pièce, lumière, caméra ─────────────────────────────
def add_plane(name, p0, p1, p2, p3, mat):
    me = bpy.data.meshes.new(name)
    me.from_pydata([p0, p1, p2, p3], [], [(0, 1, 2, 3)])
    me.update()
    ob = bpy.data.objects.new(name, me)
    bpy.context.collection.objects.link(ob)
    ob.data.materials.append(mat)
    return ob


def setup_world(scene, color, strength):
    w = bpy.data.worlds.new("w"); scene.world = w; w.use_nodes = True
    bg = w.node_tree.nodes["Background"]
    bg.inputs["Color"].default_value = (*color, 1); bg.inputs["Strength"].default_value = strength


def add_area_light(loc, target, size, energy, color=(1, 0.97, 0.92)):
    ld = bpy.data.lights.new("sun", "AREA"); ld.energy = energy; ld.size = size; ld.color = color
    ob = bpy.data.objects.new("sun", ld); bpy.context.collection.objects.link(ob)
    ob.location = loc
    d = Vector(target) - Vector(loc)
    ob.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    return ob


def make_camera(scene, loc, target, lens=40, shift=(0, 0)):
    cd = bpy.data.cameras.new("cam"); cd.lens = lens; cd.sensor_fit = "VERTICAL"; cd.sensor_height = 24
    cd.shift_x, cd.shift_y = shift
    ob = bpy.data.objects.new("cam", cd); bpy.context.collection.objects.link(ob)
    ob.location = loc
    ob.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    scene.camera = ob
    return ob


def cam_dx_bout(cfg, dx_defaut):
    """Abscisse de la direction de caméra : quand un caisson a un bout arrondi, on photographie plutôt depuis ce côté pour que la courbe se voie."""
    for _, sp in cfg.get("_caissons", []):
        b = sp.get("_bout")
        if b and b.get("cote"): return -0.55 if b["cote"] == "gauche" else 0.55
    return dx_defaut


def centre_bbox(objs, defaut):
    """Centre de la boîte englobante de tout ce qui est dessiné (meuble + éléments muraux) : on vise le milieu de l'ensemble, pas le milieu du caisson."""
    pts = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    if not pts: return defaut
    return ((min(p.x for p in pts) + max(p.x for p in pts)) / 2, (min(p.y for p in pts) + max(p.y for p in pts)) / 2, (min(p.z for p in pts) + max(p.z for p in pts)) / 2)


def fit_camera(scene, cam, objs, center, fill, direction, fill_w=0.8):
    """Éloigne/rapproche la caméra le long de `direction` jusqu'à ce que le meuble occupe `fill` de la hauteur du cadre."""
    bbox = [o.matrix_world @ Vector(c) for o in objs for c in o.bound_box]
    lo, hi = 0.3, 40.0
    for _ in range(40):
        mid = (lo + hi) / 2
        cam.location = Vector(center) + Vector(direction).normalized() * mid
        cam.rotation_euler = (Vector(center) - cam.location).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        pts = [world_to_camera_view(scene, cam, p) for p in bbox]
        h = max(p.y for p in pts) - min(p.y for p in pts)
        w = max(p.x for p in pts) - min(p.x for p in pts)
        if max(h / fill, w / fill_w) > 1: lo = mid
        else: hi = mid
    return bbox


def set_specular(node, v):
    """Blender 3.x : « Specular » ; Blender 4.x : « Specular IOR Level » (même rôle, valeur 0.5 = ancien 0.5 par défaut)."""
    for name in ("Specular", "Specular IOR Level"):
        if name in node.inputs:
            node.inputs[name].default_value = v
            return


def configure_render(scene, w, h, samples, scale):
    scene.render.engine = "CYCLES"
    cy = scene.cycles
    cy.device = "CPU"
    try:  # GPU Apple (Metal) : 5 à 10 fois plus rapide que le processeur
        prefs = bpy.context.preferences.addons["cycles"].preferences
        prefs.compute_device_type = "METAL"; prefs.get_devices()
        gpus = [d for d in prefs.devices if d.type == "METAL"]
        for d in prefs.devices: d.use = d.type == "METAL"
        if gpus: cy.device = "GPU"
    except Exception as e:
        print("GPU indisponible, rendu CPU :", e)
    print("PÉRIPHÉRIQUE DE RENDU :", cy.device)
    cy.samples = samples; cy.use_denoising = (os.environ.get('KOBO_NODENOISE') != '1'); cy.use_adaptive_sampling = True; cy.adaptive_threshold = 0.02
    try: cy.denoiser = "OPENIMAGEDENOISE"
    except Exception: pass
    try:   # débruitage allégé : le plus gros poste de temps du rendu
        cy.denoising_input_passes = "RGB"; cy.denoising_prefilter = "FAST"
    except Exception: pass
    cy.max_bounces = 6
    scene.render.resolution_x = int(w * scale); scene.render.resolution_y = int(h * scale)
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"; scene.render.image_settings.color_mode = "RGBA"
    scene.view_settings.view_transform = "Standard"
    scene.view_settings.look = "None"


def clear_scene_except(keep):
    for o in list(bpy.data.objects):
        if o not in keep:
            bpy.data.objects.remove(o, do_unlink=True)


# ───────────────────────────── rendus ─────────────────────────────
def render_demande(opt, cfg, out):
    scene = reset_scene()
    objs, info = build_furniture(cfg, opt)
    W, H, D = info["W"], info["H"], info["D"]
    Dw = info.get("Dw", D)
    wall = mat_plain("mur", (0.66, 0.60, 0.59), 0.95)
    floor = mat_plain("sol", (0.74, 0.72, 0.69), 0.85)
    if not cfg.get("_libre"): add_plane("mur", (-30, Dw, -1), (30, Dw, -1), (30, Dw, 12), (-30, Dw, 12), wall)   # meuble non collé au mur : pas de mur, on peut en faire le tour
    add_plane("sol", (-30, -40, 0), (30, -40, 0), (30, Dw + (30 if cfg.get("_libre") else 0), 0), (-30, Dw + (30 if cfg.get("_libre") else 0), 0), floor)
    if cfg.get("_libre"): add_area_light((W / 2, Dw + 3.5, H * 0.9 + 1.0), (W / 2, D / 2, H * 0.4), 5.0, 300)   # lumière côté dos pour les vues arrière
    setup_world(scene, (0.92, 0.88, 0.88), 0.30)
    add_area_light((W + 3.2, -3.6, H * 0.9 + 1.0), (W / 2, D, H * 0.4), 6.0, 520)
    cam = make_camera(scene, (0, 0, 0), (0, 0, 0), lens=45)
    c = centre_bbox(objs, (W / 2, D / 2, H / 2))
    configure_render(scene, 1200, 1735, opt["samples"], opt["scale"])
    fit_camera(scene, cam, objs, c, 0.62, (cam_dx_bout(cfg, 0.22), -1.0, 0.0), fill_w=0.84)
    cam.location.z = min(1.35, c[2] + 0.1)
    cam.rotation_euler = (Vector(c) - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.shift_y = -0.04
    scene.render.filepath = os.path.join(out, "img_demande.png")
    bpy.ops.render.render(write_still=True)


def render_ambiance(opt, cfg, out):
    scene = reset_scene()
    objs, info = build_furniture(cfg, opt)
    W, H, D = info["W"], info["H"], info["D"]
    Dw = info.get("Dw", D)
    white = mat_plain("mur_blanc", (0.92, 0.92, 0.91), 0.95)
    lilas = mat_plain("mur_gris", (0.42, 0.42, 0.52), 0.95)
    ceil_z = max(2.75, H + 0.45)
    add_plane("mur_fond", (-4, Dw, -0.01), (W + 12, Dw, -0.01), (W + 12, Dw, ceil_z), (-4, Dw, ceil_z), white)
    add_plane("mur_gauche", (0, -14, -0.01), (0, Dw, -0.01), (0, Dw, ceil_z), (0, -14, ceil_z), lilas)
    add_plane("sol", (-4, -14, 0), (W + 12, -14, 0), (W + 12, Dw, 0), (-4, Dw, 0), mat_parquet("parquet"))
    add_plane("plafond", (-4, -14, ceil_z), (W + 12, -14, ceil_z), (W + 12, Dw, ceil_z), (-4, Dw, ceil_z), white)
    setup_world(scene, (0.9, 0.92, 0.95), 0.30)
    add_area_light((W + 3.0, -2.8, 2.3), (W / 2, D, H * 0.4), 5.0, 300)
    cam = make_camera(scene, (0, 0, 0), (0, 0, 0), lens=38)
    c = (W / 2, D / 2, H / 2)
    configure_render(scene, 1600, 867, opt["samples"], opt["scale"])
    fit_camera(scene, cam, objs, c, 0.74, (0.95, -1.0, 0.10), fill_w=0.72)
    cam.location.z = 1.4
    cam.rotation_euler = (Vector(c) - cam.location).to_track_quat("-Z", "Y").to_euler()
    cam.data.shift_x = -0.12
    scene.render.filepath = os.path.join(out, "img_ambiance.png")
    bpy.ops.render.render(write_still=True)



def verifier(cfg, objs, out):
    """Compare ce qui a été dessiné à ce que dit le JSON (comptage indépendant) et écrit verification.json."""
    import collections
    bpy.context.view_layer.update()
    built = collections.Counter()
    xs = []
    for o in objs:
        base = o.name.split(".")[0]
        built[base] += 1
        if base.startswith("joue") or base in ("traverse_haute", "traverse_basse"):
            pts = [o.matrix_world @ Vector(c) for c in o.bound_box]
            xs += [p.x for p in pts]
    got = {"porte": built["porte"], "tiroir": built["tiroir"], "etagere": built["shelf"], "intercalaire": built["sep"], "tringle": built["tringle"],
           "caissons": built["traverse_haute"] or built["joue_gauche"] or built["joue_g"], "largeur_mm": round((max(xs) - min(xs)) * 1000) if xs else 0}
    want = count_raw(cfg)
    lignes, ok = [], True
    fp = formes_mod.toutes_pieces(cfg)
    if fp:   # formes libres : chaque pièce du JSON doit exister dans la 3D, et l'encombrement doit correspondre
        dess = [o for o in objs if o.name.startswith("forme|")]
        lo, hi = formes_mod.bbox(fp)
        pts = [o.matrix_world @ Vector(c) for o in dess for c in o.bound_box]
        dim = (round((max(p.x for p in pts) - min(p.x for p in pts)) * 1000), round((max(p.y for p in pts) - min(p.y for p in pts)) * 1000), round((max(p.z for p in pts) - min(p.z for p in pts)) * 1000)) if pts else (0, 0, 0)
        att = (round(hi[0] - lo[0]), round(hi[1] - lo[1]), round(hi[2] - lo[2]))
        for lib, w_, g_, tol in (("pièces en formes libres", len([q for q in fp if q.get("visible") is not False]), len(dess), 0), ("largeur (mm)", att[0], dim[0], 2), ("profondeur (mm)", att[1], dim[1], 2), ("hauteur (mm)", att[2], dim[2], 2)):
            bon = abs(w_ - g_) <= tol; ok = ok and bon
            lignes.append({"element": lib, "json": w_, "dessine": g_, "ok": bon})
        if (cfg.get("meuble") or {}).get("formes_seules"):
            json.dump({"ok": ok, "lignes": lignes, "non_dessine": non_dessines(cfg)}, open(os.path.join(out, "verification.json"), "w"), ensure_ascii=False)
            return
    labels = {"porte": "portes", "tiroir": "tiroirs", "etagere": "étagères", "intercalaire": "intercalaires", "tringle": "tringles", "caissons": "caissons", "largeur_mm": "largeur totale (mm)"}
    for k in ("caissons", "largeur_mm", "porte", "tiroir", "etagere", "intercalaire", "tringle"):
        w, g = want[k], got[k]
        tol = 2 if k == "largeur_mm" else 0
        bon = abs(w - g) <= tol
        ok = ok and bon
        lignes.append({"element": labels[k], "json": w, "dessine": g, "ok": bon})
    json.dump({"ok": ok, "lignes": lignes, "non_dessine": non_dessines(cfg)}, open(os.path.join(out, "verification.json"), "w"), ensure_ascii=False)

def mat_stone(name, tex_path, rough=0.25, color=(0.78, 0.76, 0.72), scale=2.5):
    """Matière pierre/minéral : texture projetée en boîte (pas besoin d'UV), pour la vasque importée."""
    m = bpy.data.materials.new(name); m.use_nodes = True
    nt = m.node_tree; bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = rough
    set_specular(bsdf, 0.4)
    if tex_path and os.path.exists(tex_path):
        tc = nt.nodes.new("ShaderNodeTexCoord"); mp = nt.nodes.new("ShaderNodeMapping")
        mp.inputs["Scale"].default_value = (scale, scale, scale)
        t = nt.nodes.new("ShaderNodeTexImage"); t.image = bpy.data.images.load(tex_path); t.projection = "BOX"; t.projection_blend = 0.2
        nt.links.new(tc.outputs["Object"], mp.inputs["Vector"]); nt.links.new(mp.outputs["Vector"], t.inputs["Vector"])
        nt.links.new(t.outputs["Color"], bsdf.inputs["Base Color"])
    else:
        bsdf.inputs["Base Color"].default_value = (*color, 1)
    return m


def _studio(scene, size):
    """Fond neutre + lumière douce pour photographier une pièce seule."""
    floor = mat_plain("studio_sol", (0.80, 0.79, 0.77), 0.9)
    add_plane("studio_sol", (-6, -6, 0), (6, -6, 0), (6, 6, 0), (-6, 6, 0), floor)
    setup_world(scene, (0.93, 0.93, 0.94), 0.55)
    k = (size / 1.6) ** 2   # l'éclairement baisse avec le carré de la distance : on adapte la puissance à la taille de la pièce
    add_area_light((size * 1.2, -size * 2.5, size * 1.2), (0, 0, 0), 3.0, 260 * k)
    add_area_light((-size * 2.5, -size * 1.5, size * 1.6), (0, 0, 0), 4.0, 160 * k)


def render_parts(opt, cfg, out):
    """Photo du plan de travail seul et de la vasque seule, chacune avec sa texture (salle de bain)."""
    plan = cfg.get("plan") or {}
    vas = cfg.get("vasques") or {}
    rnd = random.Random(7)
    if plan.get("L") and plan.get("P"):
        scene = reset_scene()
        L, P = plan["L"] / 100.0, plan["P"] / 100.0
        ep = (plan.get("Ep_cm") or (plan.get("Ep") if (plan.get("Ep") or 0) >= 1 else 0) or 4) / 100.0
        tex = PLAN_TEX.get(str(plan.get("matLabel") or "").strip().lower())
        pm = mat_wood("plan", os.path.join(REPO, "textures", tex) if tex else None, (0.78, 0.76, 0.72), 0.25)
        o = add_box("plan", -L / 2, L / 2, -P / 2, P / 2, 0.0, ep, pm, "h", rnd)
        _studio(scene, max(L, P))
        cam = make_camera(scene, (0, 0, 0), (0, 0, 0), lens=45)
        configure_render(scene, 960, 640, min(opt["samples"], 14), opt["scale"])
        fit_camera(scene, cam, [o], (0, 0, ep / 2), 0.62, (0.55, -1.0, 0.75), fill_w=0.70)
        scene.render.filepath = os.path.join(out, "rendu-plan.png")
        bpy.ops.render.render(write_still=True)
    nb = vas.get("nb"); nb = 1 if nb is None else int(nb)
    if nb > 0 and plan.get("L"):
        vid = vas.get("id") or "v1"
        glb = os.path.join(REPO, "models", "vasque-%s.glb" % vid)
        if os.path.exists(glb):
            scene = reset_scene()
            before = set(bpy.data.objects)
            bpy.ops.import_scene.gltf(filepath=glb)
            new = [ob for ob in bpy.data.objects if ob not in before]
            meshes = [ob for ob in new if ob.type == "MESH"]
            root = bpy.data.objects.new("vasque_root", None); bpy.context.collection.objects.link(root)
            for ob in new:
                if ob.parent is None: ob.parent = root
            bpy.context.view_layer.update()
            pts = [ob.matrix_world @ Vector(c) for ob in meshes for c in ob.bound_box]
            sx0 = max(v.x for v in pts) - min(v.x for v in pts); sy0 = max(v.y for v in pts) - min(v.y for v in pts)
            VW, VD = (vas.get("W") or 50) / 100.0, (vas.get("D") or 35) / 100.0
            fx, fy = VW / sx0, VD / sy0
            root.scale = (fx, fy, min(fx, fy)); bpy.context.view_layer.update()
            pts = [ob.matrix_world @ Vector(c) for ob in meshes for c in ob.bound_box]
            cxv = (max(v.x for v in pts) + min(v.x for v in pts)) / 2; cyv = (max(v.y for v in pts) + min(v.y for v in pts)) / 2; mnz = min(v.z for v in pts)
            root.location = (-cxv, -cyv, -mnz)
            label = str(vas.get("finition") or plan.get("matLabel") or "").strip().lower()
            tex = PLAN_TEX.get(label)
            vm = mat_stone("vasque", os.path.join(REPO, "textures", tex) if tex else None, rough=0.5)
            chrome = mat_plain("robinet", (0.62, 0.62, 0.64), 0.2)
            for ob in meshes:
                ob.data.materials.clear()
                ob.data.materials.append(chrome if re.search(r"cygne|robinet|mitigeur|tap|bec", ob.name + (ob.parent.name if ob.parent else ""), re.I) else vm)
            bpy.context.view_layer.update()
            hz = max(v.z for v in [ob.matrix_world @ Vector(c) for ob in meshes for c in ob.bound_box]) / 2
            _studio(scene, max(VW, VD))
            cam = make_camera(scene, (0, 0, 0), (0, 0, 0), lens=45)
            configure_render(scene, 960, 640, min(opt["samples"], 14), opt["scale"])
            fit_camera(scene, cam, meshes, (0, 0, hz), 0.62, (0.5, -1.0, 0.85), fill_w=0.70)
            scene.render.filepath = os.path.join(out, "rendu-vasque.png")
            bpy.ops.render.render(write_still=True)


# Vues choisies dans l'admin (cfg["rendu"]["vues"] = {"ferme": ..., "ouvert": ...}) : direction de la caméra (x, y, z) depuis le meuble
VUES = {"arriere": (0.0, 1.0, 0.0), "arriere_gauche": (-0.55, 1.0, 0.0), "arriere_droite": (0.55, 1.0, 0.0), "face": (0.0, -1.0, 0.0), "gauche": (-0.55, -1.0, 0.0), "droite": (0.55, -1.0, 0.0), "plongee": (0.25, -1.0, 1.1), "dessus": (0.0, -0.4, 1.0),
        "zoom_gauche": (-0.3, -1.0, 0.1), "zoom_centre": (0.0, -1.0, 0.1), "zoom_droit": (0.3, -1.0, 0.1)}
ZOOM_X = {"zoom_gauche": 1 / 6.0, "zoom_centre": 0.5, "zoom_droit": 5 / 6.0}


def placer_camera(scene, cam, objs, c, W, cfg, vue):
    """Cadre le meuble selon la vue demandée ; « auto » (ou vue inconnue) garde le cadrage habituel."""
    d = VUES.get(vue or "auto")
    if not d:
        fit_camera(scene, cam, objs, c, 0.78, (cam_dx_bout(cfg, 0.18), -1.0, 0.0), fill_w=0.80)
        cam.location.z = min(1.45, c[2] + 0.1)
        cam.rotation_euler = (Vector(c) - cam.location).to_track_quat("-Z", "Y").to_euler()
        return
    fit_camera(scene, cam, objs, c, 0.78, d, fill_w=0.80)
    tgt = Vector(c)
    if vue in ZOOM_X:   # gros plan : on se rapproche d'un tiers du meuble (gauche, centre, droite)
        cs = cfg.get("_caissons") or []   # on vise un tiers des CAISSONS (pas du plan ni des étagères murales qui dépassent)
        x0 = min([ox for ox, _ in cs] or [0]) * 0.001; x1 = max([ox + sp["overall_mm"]["width"] for ox, sp in cs] or [W * 1000]) * 0.001
        tgt = Vector((x0 + ZOOM_X[vue] * (x1 - x0), c[1], c[2]))
        cam.location = tgt + (cam.location - Vector(c)) * 0.5
    elif d[2] == 0:
        cam.location.z = min(1.45, c[2] + 0.1)
    cam.rotation_euler = (tgt - cam.location).to_track_quat("-Z", "Y").to_euler()


def render_pair(opt, cfg, out):
    """Deux images rapides pour le devis : meuble fermé, puis portes et tiroirs ouverts (même caméra)."""
    scene = reset_scene()
    objs, info = build_furniture(cfg, opt, open_state=False)
    W, H, D = info["W"], info["H"], info["D"]
    Dw = info.get("Dw", D)
    verifier(cfg, objs, out)
    wall = mat_plain("mur", (0.66, 0.60, 0.59), 0.95)
    floor = mat_plain("sol", (0.74, 0.72, 0.69), 0.85)
    if not cfg.get("_libre"): add_plane("mur", (-30, Dw, -1), (30, Dw, -1), (30, Dw, 12), (-30, Dw, 12), wall)   # meuble non collé au mur : pas de mur, on peut en faire le tour
    add_plane("sol", (-30, -40, 0), (30, -40, 0), (30, Dw + (30 if cfg.get("_libre") else 0), 0), (-30, Dw + (30 if cfg.get("_libre") else 0), 0), floor)
    if cfg.get("_libre"): add_area_light((W / 2, Dw + 3.5, H * 0.9 + 1.0), (W / 2, D / 2, H * 0.4), 5.0, 300)   # lumière côté dos pour les vues arrière
    setup_world(scene, (0.92, 0.88, 0.88), 0.35)
    add_area_light((W + 3.2, -3.8, H * 0.9 + 1.0), (W / 2, D, H * 0.4), 6.0, 560)
    add_area_light((-W * 0.4 - 1.5, -3.0, H * 0.8 + 0.6), (W / 2, 0, H * 0.4), 5.0, 220)   # contre-jour doux : éclaire l'intérieur
    cam = make_camera(scene, (0, 0, 0), (0, 0, 0), lens=42)
    c = centre_bbox(objs, (W / 2, D / 2, H / 2))
    configure_render(scene, 1500, 1100, opt["samples"], opt["scale"])
    plan_clair = str((cfg.get("plan") or {}).get("matLabel") or "").strip().lower() in ("miami white", "blanc elysée", "blanc elysee", "linen cream", "white arabesque", "blanc gris", "blanc multicolore")
    if plan_clair and decor_name(cfg, opt).strip().lower() not in LIGHT_DECORS:
        scene.view_settings.exposure = -0.7
    if decor_name(cfg, opt).strip().lower() in LIGHT_DECORS:
        scene.view_settings.exposure = -1.3
        wall.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.50, 0.46, 0.45, 1)
    vues = (cfg.get("rendu") or {}).get("vues") or {}
    placer_camera(scene, cam, objs, c, W, cfg, vues.get("ferme"))
    cam.data.shift_y = 0.0
    scene.render.filepath = os.path.join(out, "rendu-ferme.png")
    bpy.ops.render.render(write_still=True)
    for o in objs:
        bpy.data.objects.remove(o, do_unlink=True)
    objs, _info = build_furniture(cfg, opt, open_state=True)
    if vues.get("ouvert") != vues.get("ferme"):   # vue différente pour l'image ouverte : on recadre
        placer_camera(scene, cam, objs, c, W, cfg, vues.get("ouvert"))
    scene.render.filepath = os.path.join(out, "rendu-ouvert.png")
    bpy.ops.render.render(write_still=True)
    if cfg.get("_libre"):   # meuble non collé au mur : on montre aussi le dos (meuble fermé, vue arrière)
        for o in objs:
            bpy.data.objects.remove(o, do_unlink=True)
        objs, _info = build_furniture(cfg, opt, open_state=False)
        placer_camera(scene, cam, objs, c, W, cfg, vues.get("arriere") or "arriere_gauche")
        scene.render.filepath = os.path.join(out, "rendu-arriere.png")
        bpy.ops.render.render(write_still=True)


def render_cotes(opt, cfg, out):
    scene = reset_scene()
    objs, info = build_furniture(cfg, opt)
    W, H, D, pl = info["W"], info["H"], info["D"], info["plinth"] * 0.001
    cais = info["caissons"]
    floor = mat_plain("sol", (1, 1, 1), 1.0)
    fl = add_plane("sol", (-30, -30, 0), (30, -30, 0), (30, 30, 0), (-30, 30, 0), floor)
    fl.is_shadow_catcher = True
    scene.render.film_transparent = True
    setup_world(scene, (1, 1, 1), 0.75)
    add_area_light((-W - 1.5, -2.5, H + 1.5), (W / 2, D / 2, H / 3), 4.0, 260)
    cam = make_camera(scene, (0, 0, 0), (0, 0, 0), lens=45)
    c = (W / 2, D / 2, H / 2)
    configure_render(scene, 1050, 2284, opt["samples"], opt["scale"])
    # meuble vu un peu depuis la gauche, comme dans le dossier : fill réduit pour laisser la place aux cotes
    fit_camera(scene, cam, objs, c, 0.66, (-0.30, -1.0, 0.0), fill_w=0.70)
    cam.location.z = min(1.4, H * 0.5)
    cam.rotation_euler = (Vector(c) - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.render.filepath = os.path.join(out, "_cotes_base.png")
    bpy.ops.render.render(write_still=True)

    # --- cotes : projection 3D -> écran ; le tracé 2D est fait par annotate_cotes.py (Python système, Pillow) ---
    res = (scene.render.resolution_x, scene.render.resolution_y)
    def P(x, y, z):
        v = world_to_camera_view(scene, cam, Vector((x, y, z)))
        return [v.x * res[0], (1 - v.y) * res[1]]
    dims = []
    def dim(p0, p1, off, txt):
        a = (p0[0] + off[0], p0[1] + off[1], p0[2] + off[2]); b = (p1[0] + off[0], p1[1] + off[1], p1[2] + off[2])
        dims.append({"p0": P(*p0), "p1": P(*p1), "a": P(*a), "b": P(*b), "label": txt})
    m = min(0.25, 0.12 + 0.03 * max(0.0, W - 1.2))  # écart des lignes de cote
    dim((0, 0, H), (W, 0, H), (0, 0, m * (2.0 if len(cais) > 1 else 1.0)), "%d mm" % round(W * 1000))   # largeur totale
    if len(cais) > 1:                                                                                  # largeur de chaque caisson
        for ox, sp in cais:
            w = sp["overall_mm"]["width"]
            dim((ox * 0.001, 0, H), ((ox + w) * 0.001, 0, H), (0, 0, m * 0.8), "%d mm" % w)
    dim((0, 0, 0), (0, 0, H), (-m, 0, 0), "%d mm" % round(H * 1000))             # hauteur totale (plinthe comprise)
    dim((0, 0, 0), (0, D, 0), (-m * 0.35, 0, -0.05), "%d mm" % round(D * 1000))   # profondeur (en bas à gauche)
    ox_r, sp_r = max(cais, key=lambda c: c[0] + c[1]["overall_mm"]["width"])
    doors = list(sp_r.get("doors", [])) + list(sp_r.get("drawers", []))
    if doors:                                                                    # façades du caisson le plus à droite
        xr = max(d["x_right_mm"] for d in doors)
        for d in sorted([d for d in doors if d["x_right_mm"] == xr], key=lambda d: d["y_bottom_mm"]):
            z0 = d["y_bottom_mm"] * 0.001 + pl
            dim((W, 0, z0), (W, 0, z0 + d["height_mm"] * 0.001), (m, 0, 0), "%d mm" % d["height_mm"])
    if pl > 0:
        dim((W, 0, 0), (W, 0, pl), (m, 0, 0), "%d mm" % round(pl * 1000))
    json.dump({"dims": dims}, open(os.path.join(out, "_cotes_dims.json"), "w"))


def main():
    opt = parse_args()
    os.makedirs(opt["out"], exist_ok=True)
    cfg = load_spec(opt["json"])
    for v in opt["only"].split(","):
        v = v.strip()
        {"demande": render_demande, "ambiance": render_ambiance, "cotes": render_cotes, "pair": render_pair, "parts": render_parts}[v](opt, cfg, opt["out"])
    print("Rendus terminés :", opt["out"])


main()
