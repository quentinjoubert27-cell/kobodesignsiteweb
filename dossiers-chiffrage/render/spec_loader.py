"""Lecture du JSON de demande (sans dépendance à Blender) : caisson principal + caissons latéraux."""
import json


def compartment(els, x, y, iW, iH, incl=False):
    """Même règle que getCompartment() du configurateur : seules les étagères qui TRAVERSENT x (début < x < fin,
    moitiés d'une même étagère fusionnées) coupent l'intercalaire ; une étagère qui s'arrête contre lui ne le coupe pas."""
    by_y = {}
    for e in els:
        if e.get("type") != "shelf" and not (incl and e.get("type") == "shelf_simple"): continue   # intercalaire secondaire : coupé aussi par les étagères secondaires
        sl = e["x_left_cm"] if e.get("x_left_cm") is not None else 0
        sr = e["x_right_cm"] if e.get("x_right_cm") is not None else iW
        if sl > x or sr < x: continue
        if e["y_cm"] not in by_y: by_y[e["y_cm"]] = [sl, sr]
        else: by_y[e["y_cm"]] = [min(by_y[e["y_cm"]][0], sl), max(by_y[e["y_cm"]][1], sr)]
    bot, top = 0, iH
    for ys, (l, r) in by_y.items():
        if l < x < r:
            if ys < y and ys > bot: bot = ys
            if ys > y and ys < top: top = ys
    return bot, top


def dedupe_elements(elements):
    """Retire les éléments identiques (même type + même clé/position) : un export peut contenir des portes en double."""
    seen, out = set(), []
    for e in elements or []:
        k = (e.get("type"), e.get("key"), e.get("y_cm"), e.get("x_cm"), e.get("x_left_cm"), e.get("x_right_cm"))
        if k in seen: continue
        seen.add(k); out.append(e)
    # façades superposées (même hauteur, l'une englobe l'autre) : la plus large est réduite à la part non couverte
    def _k(e):
        v = [float(x) for x in e["key"].split("_")]
        return v
    facs = [e for e in out if e.get("type") in ("porte", "tiroir") and e.get("key")]
    fixed = []
    for e in out:
        if e in facs:
            b, l, t, r = _k(e)
            for g in facs:
                if g is e: continue
                gb, gl, gt, gr = _k(g)
                if gb == b and gt == t and gl >= l and gr <= r and (gr - gl) < (r - l):
                    if gl == l: l = gr
                    elif gr == r: r = gl
            fmt = lambda v: str(int(v)) if float(v).is_integer() else str(v)
            e = dict(e, key="_".join(fmt(v) for v in (b, l, t, r)))
        fixed.append(e)
    out = fixed
    # intercalaires superposés (même position, même compartiment)
    seen_sep, res = set(), []
    for e in out:
        if e.get("type") in ("separator", "separator_simple"):
            b, t = compartment(out, e["x_cm"], e.get("y_cm", 0), 9999, 9999)
            k = (e["x_cm"], b, t)
            if k in seen_sep: continue
            seen_sep.add(k)
        res.append(e)
    return res


def dedupe_rects(items):
    seen, out = set(), []
    for d in items or []:
        k = (d.get("x_left_mm"), d.get("x_right_mm"), d.get("y_bottom_mm"), d.get("height_mm"))
        if k in seen: continue
        seen.add(k); out.append(d)
    return out


def fond_trous(W, H, ep, elements):
    """Zones où le fond est retiré (équipe) : éléments {type: 'sans_fond', key: 'bas_gauche_haut_droite'} en cm intérieurs.
    Retourne des rectangles en mm dans le repère du caisson (x depuis la gauche, y depuis le bas). Côté étagère ou intercalaire,
    le fond reste derrière l'épaisseur du panneau (demi-épaisseur retirée de chaque côté)."""
    out = []
    iW, iH = (W - 2 * ep) / 10.0, (H - 2 * ep) / 10.0
    for e in elements or []:
        if e.get("type") != "sans_fond" or not e.get("key"): continue
        try: k = [float(v) for v in str(e["key"]).split("_")]
        except ValueError: continue
        if len(k) < 4: continue
        x0 = ep + k[1] * 10 + (ep / 2 if k[1] > 0.5 else 0); x1 = ep + k[3] * 10 - (ep / 2 if k[3] < iW - 0.5 else 0)
        y0 = ep + k[0] * 10 + (ep / 2 if k[0] > 0.5 else 0); y1 = ep + k[2] * 10 - (ep / 2 if k[2] < iH - 0.5 else 0)
        if x1 - x0 > 5 and y1 - y0 > 5: out.append({"x_min": round(x0), "x_max": round(x1), "y_min": round(y0), "y_max": round(y1)})
    return out


def fond_rects(p):
    """Découpe le fond (x_left..x_right, y_bottom..y_top) en rectangles pleins autour de ses trous_mm."""
    x0, x1, y0, y1 = p["x_left_mm"], p["x_right_mm"], p["y_bottom_mm"], p["y_top_mm"]
    tr = p.get("trous_mm") or []
    if not tr: return [(x0, x1, y0, y1)]
    cl = lambda v, a, b: min(max(v, a), b)
    xs = sorted({x0, x1} | {cl(t["x_min"], x0, x1) for t in tr} | {cl(t["x_max"], x0, x1) for t in tr})
    ys = sorted({y0, y1} | {cl(t["y_min"], y0, y1) for t in tr} | {cl(t["y_max"], y0, y1) for t in tr})
    rows = []
    for j in range(len(ys) - 1):
        cy = (ys[j] + ys[j + 1]) / 2; runs = []
        for i in range(len(xs) - 1):
            cx = (xs[i] + xs[i + 1]) / 2
            if any(t["x_min"] < cx < t["x_max"] and t["y_min"] < cy < t["y_max"] for t in tr): continue
            if runs and runs[-1][1] == xs[i]: runs[-1][1] = xs[i + 1]
            else: runs.append([xs[i], xs[i + 1]])
        rows.append((ys[j], ys[j + 1], runs))
    out = []   # fusion verticale des bandes identiques : moins de jointures visibles
    for ya, yb, runs in rows:
        for xa, xb in runs:
            for r in out:
                if r[0] == xa and r[1] == xb and r[3] == ya: r[3] = yb; break
            else: out.append([xa, xb, ya, yb])
    return [tuple(r) for r in out]


def spec_from_elements(W, H, D, ep, elements):
    """Équivalent Python de buildTechSpec() du configurateur, pour un caisson latéral (dimensions en mm,
    éléments en cm dans le repère intérieur : y_cm / x_cm depuis l'angle intérieur bas-gauche)."""
    elements = dedupe_elements(elements)
    iW, iH = W - 2 * ep, H - 2 * ep
    sp = {"panel_thickness_mm": ep, "overall_mm": {"width": W, "height": H, "depth": D},
          "structural_panels": [
              {"type": "joue_gauche", "x_left_mm": 0, "x_right_mm": ep, "y_bottom_mm": 0, "y_top_mm": H},
              {"type": "joue_droite", "x_left_mm": W - ep, "x_right_mm": W, "y_bottom_mm": 0, "y_top_mm": H},
              {"type": "traverse_haute", "x_left_mm": ep, "x_right_mm": W - ep, "y_bottom_mm": H - ep, "y_top_mm": H},
              {"type": "traverse_basse", "x_left_mm": ep, "x_right_mm": W - ep, "y_bottom_mm": 0, "y_top_mm": ep},
              {"type": "fond", "x_left_mm": 0, "x_right_mm": W, "y_bottom_mm": 0, "y_top_mm": H}],
          "separators": [], "shelves": [], "bars": [], "doors": [], "drawers": [], "appareils": []}
    _tr = fond_trous(W, H, ep, elements)
    if _tr:
        for _p in sp["structural_panels"]:
            if _p["type"] == "fond": _p["trous_mm"] = _tr
    shelves_cm = [e for e in elements if e.get("type") == "shelf"]
    for e in elements:
        t = e.get("type")
        if t in ("shelf", "shelf_simple"):
            ym = ep + round(e["y_cm"] * 10)
            sp["shelves"].append({"x_left_mm": ep + round(e.get("x_left_cm", 0) * 10), "x_right_mm": ep + round(e.get("x_right_cm", iW / 10) * 10),
                                  "y_bottom_mm": ym, "y_top_mm": ym + ep, "thickness_mm": ep, "depth_mm": D - ep})
        elif t in ("separator", "separator_simple"):
            cx = ep + round(e["x_cm"] * 10)
            bot, top = compartment(elements, e["x_cm"], e.get("y_cm", 0), iW / 10, iH / 10, t == "separator_simple")
            sp["separators"].append({"x_left_mm": cx - ep // 2, "x_right_mm": cx + ep // 2, "y_bottom_mm": ep + bot * 10, "y_top_mm": ep + top * 10})
        elif t == "barre":
            xl = round(e.get("x_left_cm", 0) * 10); xr = round(e.get("x_right_cm", iW / 10) * 10)
            sp["bars"].append({"x_left_mm": ep + xl, "x_right_mm": ep + xr, "y_center_mm": ep + round(e["y_cm"] * 10), "diameter_mm": 28})
        elif t == "appareil" and e.get("key"):   # frigo, four… dans un compartiment : il en prend toute la place
            bot, left, top, right = [float(v) for v in e["key"].split("_")]
            sp["appareils"].append({"x_left_mm": ep + round(left * 10), "x_right_mm": ep + round(right * 10), "y_bottom_mm": ep + round(bot * 10), "y_top_mm": ep + round(top * 10), "kind": e.get("kind") or "autre"})
        elif t in ("porte", "tiroir"):
            bot, left, top, right = [float(v) for v in e["key"].split("_")]
            x_l = ep + round(left * 10); x_r = ep + round(right * 10)
            y_b, y_t = ep + round(bot * 10), ep + round(top * 10)
            rec = {"x_left_mm": x_l, "x_right_mm": x_r, "y_bottom_mm": y_b, "height_mm": y_t - y_b}
            if t == "porte" and e.get("hinge") in ("L", "R"):   # sens d'ouverture choisi par le client
                rec["hinge_explicit"] = True; rec["door_opening"] = "left" if e["hinge"] == "L" else "right"
            if t == "porte" and e.get("fixe"): rec["fixe"] = True   # façade fixe : panneau plein, sans charnières, toujours fermé
            if t == "tiroir" and e.get("enc"): rec["encastre"] = True   # tiroir encastré : derrière une porte (équipe)
            sp["doors" if t == "porte" else "drawers"].append(rec)
    return sp


def load_spec(path):
    cfg = json.load(open(path, encoding="utf-8"))
    if (cfg.get("meuble") or {}).get("formes_seules"):   # meuble fait uniquement de formes libres (plaques / rubans) : pas de caisson droit
        import formes
        lo, hi = formes.bbox(formes.toutes_pieces(cfg))
        cfg["_spec"] = {"overall_mm": {"width": round(hi[0] - lo[0]), "height": round(hi[2]), "depth": round(hi[1] - lo[1])},
                        "panel_thickness_mm": (cfg["meuble"].get("epaisseur_mm") or formes.EP), "structural_panels": [], "separators": [], "shelves": [], "doors": [], "drawers": [], "bars": []}
        cfg["_caissons"] = []
        return cfg
    spec = cfg.get("technical_spec")
    if not spec and cfg.get("type") == "biblio":  # ancien export bibliothèque (cm)
        L, H, P = cfg["L_cm"] * 10, cfg["H_cm"] * 10, cfg["P_cm"] * 10
        spec = spec_from_elements(L, H, P, 18, cfg.get("elements", []))
    if not spec and cfg.get("meuble") and cfg.get("elements") is not None:  # export sans technical_spec : on le reconstruit
        m = cfg["meuble"]
        spec = spec_from_elements(round(m["L"] * 10), round(m["H"] * 10), round(m["P"] * 10), 18, cfg.get("elements", []))
    if not spec:
        raise SystemExit("JSON sans technical_spec : rien à dessiner.")
    spec["doors"] = dedupe_rects(spec.get("doors"))
    spec["drawers"] = dedupe_rects(spec.get("drawers"))
    # la liste d'éléments fait foi : l'ancien technical_spec comptait toutes les étagères sur la largeur complète
    if cfg.get("elements") is not None and cfg.get("meuble") and spec.get("overall_mm"):
        m = cfg["meuble"]
        rebuilt = spec_from_elements(spec["overall_mm"]["width"], spec["overall_mm"]["height"], spec["overall_mm"]["depth"], spec.get("panel_thickness_mm", 18), cfg["elements"])
        rebuilt["materials"] = spec.get("materials")
        spec = rebuilt
    cfg["_spec"] = spec
    ep = spec.get("panel_thickness_mm", 18)
    D = spec["overall_mm"]["depth"]; Lmain = spec["overall_mm"]["width"]
    # caissons : [(x_origine_mm, spec)] ; le principal part de 0, les latéraux se collent de part et d'autre
    cais = [(0, spec)]
    side = cfg.get("tvSide") or {}
    # caissons empilés (niveau > 0) : posés sur leur colonne, à la hauteur y_cm ; les autres sont des colonnes côte à côte
    spec["_oy_mm"] = round(float((cfg.get("meuble") or {}).get("y_start_cm") or 0) * 10)   # caisson principal suspendu
    if (cfg.get("meuble") or {}).get("sans_fond"): spec["_sans_fond"] = True   # caisson ouvert à l'arrière (équipe)
    _m_ = cfg.get("meuble") or {}
    if (_m_.get("Pg_cm") or 0) > 0 and (_m_.get("Pd_cm") or 0) > 0: spec["_pl_mm"] = round(_m_["Pg_cm"] * 10); spec["_pr_mm"] = round(_m_["Pd_cm"] * 10)   # deux profondeurs : fond en biais (équipe)
    spec["_pieds_mm"] = round(float((cfg.get("meuble") or {}).get("pieds_cm") or 0) * 10)   # pieds propres à ce caisson (0 = au sol)
    if (cfg.get("meuble") or {}).get("sans_bas"): spec["_sans_bas"] = True   # caisson sans traverse basse (électroménager au sol)
    if (cfg.get("meuble") or {}).get("bout"): spec["_bout"] = cfg["meuble"]["bout"]   # bout arrondi (réservé à l'équipe)
    if (cfg.get("meuble") or {}).get("niche"): spec["_niche"] = cfg["meuble"]["niche"]   # niche arquée (équipe)
    if (cfg.get("meuble") or {}).get("pente"): spec["_pente"] = cfg["meuble"]["pente"]   # pente du dessus (équipe)
    if (cfg.get("meuble") or {}).get("arche_cm"): spec["_arche_mm"] = round(float(cfg["meuble"]["arche_cm"]) * 10)   # arche de façade (équipe)
    mx = (cfg.get("meuble") or {}).get("x_start_cm")   # abscisse du caisson principal quand le JSON donne les positions (espaces libres)
    def absx(r, fallback):
        return round((r["x_cm"] - mx) * 10) if (mx is not None and r.get("x_cm") is not None) else fallback
    left_cols = [r for r in (side.get("left") or []) if not r.get("niveau")]
    col_x = {len(left_cols): 0}
    col_sb = {len(left_cols): bool((cfg.get("meuble") or {}).get("sans_bas"))}   # colonnes dont le bas est un caisson sans bas (leurs côtés touchent le sol)
    col_pd = {len(left_cols): round(float((cfg.get("meuble") or {}).get("pieds_cm") or 0) * 10)}   # pieds de chaque colonne (mm)
    col_xcm = {len(left_cols): mx}   # abscisse (cm) du bord gauche de chaque colonne, pour décaler un caisson du dessus aligné à droite / centré
    off = 0
    for r in left_cols:
        W = round(r["W_cm"] * 10); off += W
        x = absx(r, -off)
        sp0 = spec_from_elements(W, round(r["H_cm"] * 10), round(float(r.get("P_cm") or D / 10) * 10), ep, r.get("elements", []))
        sp0["_oy_mm"] = round(float(r.get("y_cm") or 0) * 10)
        sp0["_pieds_mm"] = 0 if r.get("y_cm") else round(float(r.get("pieds_cm") or 0) * 10)
        if r.get("sans_fond"): sp0["_sans_fond"] = True
        if (r.get("Pg_cm") or 0) > 0 and (r.get("Pd_cm") or 0) > 0: sp0["_pl_mm"] = round(r["Pg_cm"] * 10); sp0["_pr_mm"] = round(r["Pd_cm"] * 10)
        if r.get("sans_bas"): sp0["_sans_bas"] = True
        if r.get("bout"): sp0["_bout"] = r["bout"]
        if r.get("niche"): sp0["_niche"] = r["niche"]
        if r.get("pente"): sp0["_pente"] = r["pente"]
        if r.get("arche_cm"): sp0["_arche_mm"] = round(float(r["arche_cm"]) * 10)
        cais.append((x, sp0))
        if r.get("col") is not None: col_x[r["col"]] = x; col_xcm[r["col"]] = r.get("x_cm"); col_sb[r["col"]] = bool(r.get("sans_bas")); col_pd[r["col"]] = sp0["_pieds_mm"]
    off = Lmain
    for r in [r for r in (side.get("right") or []) if not r.get("niveau")]:
        W = round(r["W_cm"] * 10)
        x = absx(r, off)
        sp0 = spec_from_elements(W, round(r["H_cm"] * 10), round(float(r.get("P_cm") or D / 10) * 10), ep, r.get("elements", []))
        sp0["_oy_mm"] = round(float(r.get("y_cm") or 0) * 10)
        sp0["_pieds_mm"] = 0 if r.get("y_cm") else round(float(r.get("pieds_cm") or 0) * 10)
        if r.get("sans_fond"): sp0["_sans_fond"] = True
        if (r.get("Pg_cm") or 0) > 0 and (r.get("Pd_cm") or 0) > 0: sp0["_pl_mm"] = round(r["Pg_cm"] * 10); sp0["_pr_mm"] = round(r["Pd_cm"] * 10)
        if r.get("sans_bas"): sp0["_sans_bas"] = True
        if r.get("bout"): sp0["_bout"] = r["bout"]
        if r.get("niche"): sp0["_niche"] = r["niche"]
        if r.get("pente"): sp0["_pente"] = r["pente"]
        if r.get("arche_cm"): sp0["_arche_mm"] = round(float(r["arche_cm"]) * 10)
        cais.append((x, sp0))
        if r.get("col") is not None: col_x[r["col"]] = x; col_xcm[r["col"]] = r.get("x_cm"); col_sb[r["col"]] = bool(r.get("sans_bas")); col_pd[r["col"]] = sp0["_pieds_mm"]
        off += W
    for r in (side.get("left") or []) + (side.get("right") or []):
        if not r.get("niveau") or r.get("col") not in col_x: continue
        W = round(r["W_cm"] * 10)
        sp = spec_from_elements(W, round(r["H_cm"] * 10), round(float(r.get("P_cm") or D / 10) * 10), ep, r.get("elements", []))
        sp["_oy_mm"] = round(float(r.get("y_cm", 0)) * 10)
        if r.get("sans_fond"): sp["_sans_fond"] = True
        if r.get("sans_bas"): sp["_sans_bas"] = True
        if r.get("bout"): sp["_bout"] = r["bout"]
        if r.get("niche"): sp["_niche"] = r["niche"]
        if r.get("pente"): sp["_pente"] = r["pente"]
        if r.get("arche_cm"): sp["_arche_mm"] = round(float(r["arche_cm"]) * 10)
        if col_sb.get(r["col"]): sp["_col_sans_bas"] = True
        sp["_col_pieds_mm"] = col_pd.get(r["col"], 0)
        bx = col_xcm.get(r["col"]); dx = round((r["x_cm"] - bx) * 10) if (bx is not None and r.get("x_cm") is not None) else 0   # alignement propre au caisson du dessus
        cais.append((col_x[r["col"]] + dx, sp))
    # ponts : caissons suspendus au-dessus d'un espace libre
    for e in (side.get("espaces") or []):
        pt = e.get("pont")
        if not pt or mx is None or pt.get("x_cm") is None: continue
        W = round(pt["W_cm"] * 10)
        sp = spec_from_elements(W, round(pt["H_cm"] * 10), round(float(pt.get("P_cm") or D / 10) * 10), ep, pt.get("elements", []))
        sp["_oy_mm"] = round(float(pt.get("y_cm", 0)) * 10)
        if pt.get("sans_fond"): sp["_sans_fond"] = True
        if pt.get("sans_bas"): sp["_sans_bas"] = True
        cais.append((round((pt["x_cm"] - mx) * 10), sp))
    if side.get("top"):
        print("Avertissement : caisson « dessus » (tvSide.top) non dessiné.")
    xmin = min(x for x, _ in cais); xmax = max(x + sp["overall_mm"]["width"] for x, sp in cais)
    mm_ = cfg.get("meuble") or {}
    tabs = [t for t in (mm_.get("tablettes") or []) if t.get("long_cm")]   # étagères entre le mur et le meuble (équipe)
    TM = 80   # épaisseur du mur dessiné au bout des étagères quand « meuble collé à un mur » est coché
    tl = []   # (x gauche, x droite, y, profondeur) avant décalage
    for t in tabs:
        l_ = round(float(t["long_cm"]) * 10)
        if t.get("x_cm") is not None and mx is not None: xl = round((float(t["x_cm"]) - mx) * 10)
        elif t.get("cote") == "droite": xl = xmax
        else: xl = xmin - l_
        tl.append((xl, xl + l_, round(float(t.get("y_cm") or 0) * 10), round(float(t.get("prof_cm") or D / 10) * 10), t.get("cote")))
    murs = []
    for cote, flag in (("gauche", "mur_gauche"), ("droite", "mur_droit")):
        sel = [t for t in tl if t[4] == cote]
        if not sel or not mm_.get(flag): continue
        murs.append((min(t[0] for t in sel) - TM, min(t[0] for t in sel)) if cote == "gauche" else (max(t[1] for t in sel), max(t[1] for t in sel) + TM))
    mu_ = []   # éléments muraux libres (équipe) : (type, x gauche, x droite, y bas, y haut, profondeur)
    for u in (mm_.get("muraux") or []):
        l_ = round(float(u.get("long_cm") or 0) * 10); pr_ = round(float(u.get("prof_cm") or D / 10) * 10)
        if l_ <= 0: continue
        if mx is None: continue
        ax = round((float(u.get("x_cm") or 0) - mx) * 10)
        if u.get("type") == "tete":   # tête de lit : panneau derrière le meuble (contre le mur), matériau propre
            yb_ = round(float(u.get("y_cm") or 0) * 10); mu_.append(("tete", ax, ax + l_, yb_, yb_ + round(float(u.get("haut_cm") or 120) * 10), max(5, round(float(u.get("prof_cm") or 2) * 10)), {"mat": u.get("mat_nom")})); continue
        if u.get("type") == "facade":   # façade fixée au mur : panneau plein de 20 mm
            yb_ = round(float(u.get("y_cm") or 0) * 10); mu_.append(("facade", ax, ax + l_, yb_, yb_ + round(float(u.get("haut_cm") or 80) * 10), 20, None)); continue
        if u.get("type") == "intercalaire": mu_.append(("intercalaire", ax - ep // 2, ax + ep // 2, round(float(u.get("y_cm") or 0) * 10), round(float(u.get("y_cm") or 0) * 10) + l_, pr_, None))
        else:
            ar_ = u.get("arrondi") if u.get("arrondi") in ("gauche", "droit", "deux") else None   # coins avant arrondis de l'étagère
            mu_.append(("etagere", ax, ax + l_, round(float(u.get("y_cm") or 0) * 10) - ep, round(float(u.get("y_cm") or 0) * 10), pr_,
                        {"arrondi": ar_, "r": round(float(u.get("rayon_cm") or 0) * 10)} if ar_ else None))
    pl_ = mm_.get("plan_travail")   # plan de travail posé sur le meuble : peut dépasser à gauche, à droite et devant (partie dans le vide)
    if pl_ and mx is not None and pl_.get("long_cm"):
        th_ = max(10, round(float(pl_.get("ep_cm") or 3.8) * 10)); ax = round((float(pl_.get("x_cm") or 0) - mx) * 10); yb_ = round(float(pl_.get("y_cm") or 0) * 10)   # dessous du plan = dessus du caisson
        mu_.append(("plan", ax, ax + round(float(pl_["long_cm"]) * 10), yb_, yb_ + th_, round(float(pl_.get("prof_cm") or D / 10) * 10), {"mat": pl_.get("mat_nom"), "ar": round(float(pl_.get("depasse_ar_cm") or 0) * 10)}))
    for e in (side.get("espaces") or []):   # appareils (frigo, four…) logés dans un espace libre : ils en prennent la largeur
        ap = e.get("appareil")
        if not ap or mx is None or e.get("x_cm") is None: continue
        ax = round((float(e["x_cm"]) - mx) * 10); yb_ = round(float(ap.get("y_cm") or 0) * 10)
        mu_.append(("appareil", ax, ax + round(float(e.get("L_cm") or ap.get("L_cm") or 0) * 10), yb_, yb_ + round(float(ap.get("H_cm") or 0) * 10), round(float(ap.get("P_cm") or D / 10) * 10), {"kind": ap.get("type"), "porte": bool(ap.get("porte"))}))
    xmin = min([xmin] + [t[0] for t in tl] + [m[0] for m in murs] + [u[1] for u in mu_])
    xmax = max([xmax] + [t[1] for t in tl] + [u[2] for u in mu_])
    cfg["_panneau_seul"] = bool(mm_.get("panneau_seul")) and any(t[0] == "tete" for t in mu_)   # panneau mural seul : le meuble n'est pas dessiné
    cfg["_muraux"] = [(t, a - xmin, b_ - xmin, yb, yt, pr, ex) for t, a, b_, yb, yt, pr, ex in mu_]
    cfg["_tablettes"] = [(a - xmin, b - xmin, y_, d_) for a, b, y_, d_, _ in tl]
    cfg["_murs_tab"] = [(a - xmin, b - xmin) for a, b in murs]
    cfg["_caissons"] = [(x - xmin, sp) for x, sp in cais]
    if mm_.get("dos_libre"):   # meuble non collé au mur du fond : joue arrière pleine épaisseur, visible
        for _x, _sp in cais: _sp["_dos_libre"] = True
    cfg["_libre"] = bool(mm_.get("dos_libre"))
    return cfg


def count_raw(cfg):
    """Comptage fait directement sur le JSON brut (indépendant du dessin) : ce qui DOIT apparaître dans la 3D."""
    def tally(els):
        els = dedupe_elements(els or [])
        c = {"porte": 0, "tiroir": 0, "etagere": 0, "intercalaire": 0, "tringle": 0}
        for e in els:
            t = e.get("type")
            if t == "porte": c["porte"] += 1
            elif t == "tiroir": c["tiroir"] += 1
            elif t in ("shelf", "shelf_simple"): c["etagere"] += 1
            elif t in ("separator", "separator_simple"): c["intercalaire"] += 1
            elif t == "barre": c["tringle"] += 1
        return c
    tot = {"porte": 0, "tiroir": 0, "etagere": 0, "intercalaire": 0, "tringle": 0, "caissons": 0, "largeur_mm": 0}
    spec = cfg.get("technical_spec") or {}
    main_els = cfg.get("elements")
    if main_els is None and spec:   # pas de liste d'éléments : on retombe sur le technical_spec
        main_els = ([{"type": "porte", "key": "x%d" % i} for i, _ in enumerate(spec.get("doors", []))] + [{"type": "tiroir", "key": "y%d" % i} for i, _ in enumerate(spec.get("drawers", []))]
                    + [{"type": "shelf", "y_cm": i, "x_left_cm": 0, "x_right_cm": 1} for i, _ in enumerate(spec.get("shelves", []))]
                    + [{"type": "separator", "x_cm": i, "y_cm": 0} for i, _ in enumerate(spec.get("separators", []))])
    lists = [main_els or []]
    widths = [((cfg.get("meuble") or {}).get("L") or (spec.get("overall_mm") or {}).get("width", 0) / 10) * 10]
    side = cfg.get("tvSide") or {}
    for k in ("left", "right"):
        v = side.get(k) or []
        for r in (v if isinstance(v, list) else [v]):
            if r and r.get("W_cm"):
                lists.append(r.get("elements") or [])
                if not r.get("niveau"): widths.append(r["W_cm"] * 10)   # un caisson empilé n'allonge pas le meuble
    for e in (side.get("espaces") or []):
        widths.append(e.get("L_cm", 0) * 10)               # un espace libre compte dans la longueur totale
        pt = e.get("pont")
        if pt and pt.get("W_cm"): lists.append(pt.get("elements") or [])
    for l in lists:
        c = tally(l)
        for k in c: tot[k] += c[k]
    tot["caissons"] = len(lists); tot["largeur_mm"] = round(sum(widths))
    return tot


def non_dessines(cfg):
    """Éléments présents dans le JSON que le rendu 3D ne dessine pas (à signaler plutôt que de les ignorer en silence)."""
    out = []
    side = cfg.get("tvSide") or {}
    if side.get("top"): out.append("caisson du dessus (tvSide.top)")
    if cfg.get("caisson2"): out.append("caisson d'angle")
    if cfg.get("cableHoles"): out.append("passage(s) de câbles")
    if cfg.get("plan"): out.append("plan de travail")
    if cfg.get("vasques"): out.append("vasque(s)")
    return out
