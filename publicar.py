"""Publicador de videos por código (YouTube, Facebook, Instagram).

Las claves NO se guardan en archivos compartidos: se leen de variables de entorno.
  YT_CLIENT_ID, YT_CLIENT_SECRET            -> app OAuth de Google Cloud (proyecto publicador-videos)
  YT_REFRESH_[CANAL]                        -> un refresh token por canal (LEYENDAS, HISTORIAS)
  META_PAGE_ID, META_PAGE_TOKEN             -> página de Facebook (token de página de larga duración)
  IG_USER_ID                                -> cuenta de Instagram conectada a esa página

Uso:
  python publicar.py yt-url                          # link de autorización de Google
  python publicar.py yt  [canal] [video] [meta.json] [--miniatura img]
  python publicar.py fb  [video] [meta.json]
  python publicar.py ig  [video] [meta.json]
  python publicar.py calendario calendario.json      # publica lo que toque según fechas
  python publicar.py comentarios                     # guarda comentarios sin responder (FB/IG)
  python publicar.py responder                       # publica las respuestas de respuestas.json

meta.json: {"titulo": "...", "descripcion": "...", "etiquetas": [...],
            "fecha": "2026-11-24T19:00:00-05:00", "ia": true}
"""
import json, os, sys, time, datetime as dt
import requests

GV = "v21.0"
REDIRECT = "http://localhost:8765/"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube"


AQUI = os.path.dirname(os.path.abspath(__file__))
SECRETOS = os.path.join(AQUI, "secretos.json")  # solo en el PC de RAMON, nunca en carpetas compartidas


def _sec():
    try:
        return json.load(open(SECRETOS, encoding="utf-8"))
    except FileNotFoundError:
        return {}


def guardar(**kv):
    d = _sec(); d.update(kv)
    json.dump(d, open(SECRETOS, "w", encoding="utf-8"), indent=2)


def env(n):
    v = os.environ.get(n) or _sec().get(n)
    if not v:
        sys.exit(f"Falta la clave {n} (variable de entorno o secretos.json)")
    return v


def autorizar_google(canal):
    """Abre el navegador, espera la autorización en localhost:8765 y guarda el refresh token."""
    import http.server, webbrowser, urllib.parse
    from urllib.parse import urlencode
    q = dict(client_id=env("YT_CLIENT_ID"), redirect_uri=REDIRECT, response_type="code",
             scope=SCOPES, access_type="offline", prompt="consent select_account")
    codigo = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if "code" in qs or "error" in qs:
                codigo["c"] = qs.get("code", [None])[0]
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write("Listo. Ya puedes cerrar esta pestana.".encode())
        def log_message(self, *a): pass

    srv = http.server.HTTPServer(("localhost", 8765), H)
    webbrowser.open("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(q))
    print("Autoriza en el navegador (elige la cuenta del canal", canal, ")...")
    while "c" not in codigo:
        srv.handle_request()
    if not codigo["c"]:
        sys.exit("Autorización cancelada")
    r = requests.post("https://oauth2.googleapis.com/token", data=dict(
        code=codigo["c"], client_id=env("YT_CLIENT_ID"), client_secret=env("YT_CLIENT_SECRET"),
        redirect_uri=REDIRECT, grant_type="authorization_code"))
    r.raise_for_status(); d = r.json()
    ch = requests.get("https://www.googleapis.com/youtube/v3/channels", params=dict(part="snippet", mine="true"),
                      headers={"Authorization": f"Bearer {d['access_token']}"}).json()
    nombre = ch["items"][0]["snippet"]["title"] if ch.get("items") else "?"
    guardar(**{f"YT_REFRESH_{canal.upper()}": d["refresh_token"], f"YT_NOMBRE_{canal.upper()}": nombre})
    print("Canal autorizado:", nombre, flush=True)


def _portapapeles():
    import subprocess
    return subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
                          capture_output=True, text=True).stdout.strip()


def autorizar_meta():
    """Lee del portapapeles el token del Explorador y la clave secreta de la app; guarda un token de página que no vence."""
    app_id = "1131659926421628"
    input("1) Copia el token del Explorador (boton de copiar junto a 'Token de acceso') y pulsa Enter aqui...")
    corto = _portapapeles()
    if not corto.startswith("EAA"):
        sys.exit("Lo copiado no parece un token de Meta (debe empezar por EAA). Vuelve a intentarlo.")
    print("   Token leido.")
    input("2) Ahora copia la Clave secreta de la app y pulsa Enter aqui...")
    secreto = _portapapeles()
    if len(secreto) != 32:
        sys.exit("Lo copiado no parece la clave secreta (son 32 letras y numeros). Vuelve a intentarlo.")
    print("   Clave leida.")
    r = requests.get(f"https://graph.facebook.com/{GV}/oauth/access_token", params=dict(
        grant_type="fb_exchange_token", client_id=app_id, client_secret=secreto, fb_exchange_token=corto))
    if not r.ok:
        sys.exit("Meta respondio: " + str(r.json().get("error", {}).get("message", r.status_code)))
    largo = r.json()["access_token"]
    pags = requests.get(f"https://graph.facebook.com/{GV}/me/accounts", params=dict(
        fields="id,name,access_token,instagram_business_account{id,username}", access_token=largo)).json().get("data", [])
    if not pags:
        sys.exit("No encontre paginas: al generar el token hay que marcar la pagina Leyendas del Monte.")
    for p in pags:
        print("  -", p["name"], (p.get("instagram_business_account") or {}).get("username", "(sin Instagram)"))
    p = next((p for p in pags if "leyendas" in p["name"].lower()), pags[0])
    guardar(META_PAGE_ID=p["id"], META_PAGE_TOKEN=p["access_token"],
            IG_USER_ID=(p.get("instagram_business_account") or {}).get("id", ""))
    import subprocess
    subprocess.run(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value ' '"])
    print("Guardada la pagina:", p["name"])


def unix(fecha):
    return int(dt.datetime.fromisoformat(fecha).timestamp())


# ---------------- YouTube ----------------
def yt_url():
    from urllib.parse import urlencode
    q = dict(client_id=env("YT_CLIENT_ID"), redirect_uri=REDIRECT, response_type="code",
             scope=SCOPES, access_type="offline", prompt="consent select_account")
    print("https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(q))


def yt_token(canal):
    r = requests.post("https://oauth2.googleapis.com/token", data=dict(
        client_id=env("YT_CLIENT_ID"), client_secret=env("YT_CLIENT_SECRET"),
        refresh_token=env(f"YT_REFRESH_{canal.upper()}"), grant_type="refresh_token"))
    r.raise_for_status()
    return r.json()["access_token"]


def yt(canal, video, meta, miniatura=None):
    tok = yt_token(canal)
    h = {"Authorization": f"Bearer {tok}"}
    status = {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
              "containsSyntheticMedia": bool(meta.get("ia", True))}
    if meta.get("fecha") and unix(meta["fecha"]) > time.time() + 15 * 60:
        f = dt.datetime.fromisoformat(meta["fecha"]).astimezone(dt.timezone.utc)
        status["publishAt"] = f.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    elif meta.get("fecha"):
        status["privacyStatus"] = "public"  # la hora ya paso: se publica de una vez
    body = {"snippet": {"title": meta["titulo"][:100], "description": meta["descripcion"],
                        "tags": meta.get("etiquetas", []), "categoryId": "24",
                        "defaultLanguage": "es", "defaultAudioLanguage": "es"},
            "status": status}
    size = os.path.getsize(video)
    r = requests.post("https://www.googleapis.com/upload/youtube/v3/videos",
                      params=dict(uploadType="resumable", part="snippet,status"),
                      headers={**h, "X-Upload-Content-Type": "video/mp4",
                               "X-Upload-Content-Length": str(size)}, json=body)
    r.raise_for_status()
    with open(video, "rb") as fh:
        r = requests.put(r.headers["Location"], data=fh,
                         headers={**h, "Content-Type": "video/mp4"})
    r.raise_for_status()
    vid = r.json()["id"]
    extras_yt(canal, vid, meta, miniatura, h)
    print("YouTube OK:", f"https://youtu.be/{vid}", status)
    return vid


def extras_yt(canal, vid, meta, miniatura=None, h=None):
    """Miniatura y lista de reproduccion. Si fallan NO se vuelve a subir el video."""
    h = h or {"Authorization": f"Bearer {yt_token(canal)}"}
    if miniatura:
        with open(miniatura, "rb") as fh:
            m = requests.post("https://www.googleapis.com/upload/youtube/v3/thumbnails/set",
                              params={"videoId": vid}, headers={**h, "Content-Type": "image/png"}, data=fh)
        if not m.ok:
            print("Miniatura no aplicada (verifica el canal por telefono en youtube.com/verify):", m.status_code)
    if meta.get("playlist"):
        api = "https://www.googleapis.com/youtube/v3"
        pls = requests.get(f"{api}/playlists", params=dict(part="snippet", mine="true", maxResults=50),
                           headers=h).json().get("items", [])
        pid = next((x["id"] for x in pls if x["snippet"]["title"] == meta["playlist"]), None)
        if not pid:
            pid = requests.post(f"{api}/playlists", params=dict(part="snippet,status"), headers=h, json={
                "snippet": {"title": meta["playlist"]}, "status": {"privacyStatus": "public"}}).json().get("id")
        if pid:
            requests.post(f"{api}/playlistItems", params=dict(part="snippet"), headers=h, json={
                "snippet": {"playlistId": pid, "resourceId": {"kind": "youtube#video", "videoId": vid}}})


# ---------------- Facebook (Reels de página) ----------------
def fb(video, meta):
    page, tok = env("META_PAGE_ID"), env("META_PAGE_TOKEN")
    base = f"https://graph.facebook.com/{GV}/{page}/video_reels"
    r = requests.post(base, data=dict(upload_phase="start", access_token=tok))
    r.raise_for_status()
    vid = r.json()["video_id"]
    with open(video, "rb") as fh:
        r = requests.post(f"https://rupload.facebook.com/video-upload/{GV}/{vid}",
                          headers={"Authorization": f"OAuth {tok}", "offset": "0",
                                   "file_size": str(os.path.getsize(video))}, data=fh)
    r.raise_for_status()
    data = dict(upload_phase="finish", video_id=vid, access_token=tok,
                description=f'{meta["titulo"]}\n\n{meta["descripcion"]}')
    if meta.get("fecha") and unix(meta["fecha"]) > time.time() + 15 * 60:
        data.update(video_state="SCHEDULED", scheduled_publish_time=unix(meta["fecha"]))
    else:
        data.update(video_state="PUBLISHED")
    r = requests.post(base, data=data)
    r.raise_for_status()
    print("Facebook OK:", vid, data.get("video_state"))
    return vid


# ---------------- Instagram (Reels; no permite programar: se publica al ejecutar) ----------------
def ig(video, meta, fb_id=None):
    user, tok = env("IG_USER_ID"), env("META_PAGE_TOKEN")
    caption = f'{meta["titulo"]}\n\n{meta["descripcion"]}'[:2200]
    fuente = None
    if fb_id:  # el reel ya subido a Facebook da un enlace publico del video: Instagram lo descarga solo
        fuente = requests.get(f"https://graph.facebook.com/{GV}/{fb_id}",
                              params=dict(fields="source", access_token=tok)).json().get("source")
    if fuente:
        r = requests.post(f"https://graph.facebook.com/{GV}/{user}/media", data=dict(
            media_type="REELS", video_url=fuente, caption=caption,
            share_to_feed="true", access_token=tok))
        r.raise_for_status()
        cid = r.json()["id"]
    else:
        r = requests.post(f"https://graph.facebook.com/{GV}/{user}/media", data=dict(
            media_type="REELS", upload_type="resumable", caption=caption,
            share_to_feed="true", access_token=tok))
        r.raise_for_status()
        cid = r.json()["id"]
        size = os.path.getsize(video)
        with open(video, "rb") as fh:
            r = requests.post(f"https://rupload.facebook.com/ig-api-upload/{GV}/{cid}",
                              headers={"Authorization": f"OAuth {tok}", "offset": "0",
                                       "file_size": str(size), "Content-Length": str(size)},
                              data=fh.read())
        r.raise_for_status()
    for _ in range(60):
        s = requests.get(f"https://graph.facebook.com/{GV}/{cid}",
                         params=dict(fields="status_code,status", access_token=tok)).json()
        if s.get("status_code") == "FINISHED":
            break
        if s.get("status_code") == "ERROR":
            sys.exit(f"Instagram rechazó el video: {s}")
        time.sleep(10)
    r = requests.post(f"https://graph.facebook.com/{GV}/{user}/media_publish",
                      data=dict(creation_id=cid, access_token=tok))
    r.raise_for_status()
    print("Instagram OK:", r.json()["id"])


# ---------------- Comentarios (Facebook e Instagram) ----------------
def comentarios(salida="comentarios-pendientes.json"):
    """Guarda los comentarios que aun no tienen respuesta de la pagina/cuenta."""
    page, tok, igu = env("META_PAGE_ID"), env("META_PAGE_TOKEN"), env("IG_USER_ID")
    g = lambda ruta, **q: requests.get(f"https://graph.facebook.com/{GV}/{ruta}",
                                       params=dict(access_token=tok, **q)).json()
    pend = []
    vids = g(f"{page}/videos", fields="id,description,comments.limit(50){id,message,from,comments.limit(20){from}}", limit=25)
    for v in vids.get("data", []):
        for c in (v.get("comments") or {}).get("data", []):
            if (c.get("from") or {}).get("id") == page:
                continue
            if any((r.get("from") or {}).get("id") == page for r in (c.get("comments") or {}).get("data", [])):
                continue
            pend.append(dict(red="fb", id=c["id"], texto=c.get("message", ""),
                             video=(v.get("description") or "")[:60]))
    if igu:
        yo = g(igu, fields="username").get("username")
        med = g(f"{igu}/media", fields="id,caption,comments.limit(50){id,text,username,replies{username}}", limit=25)
        for m in med.get("data", []):
            for c in (m.get("comments") or {}).get("data", []):
                if c.get("username") == yo:
                    continue
                if any(r.get("username") == yo for r in (c.get("replies") or {}).get("data", [])):
                    continue
                pend.append(dict(red="ig", id=c["id"], texto=c.get("text", ""), autor=c.get("username"),
                                 video=(m.get("caption") or "")[:60]))
    if "error" in vids:
        print("FB comentarios:", vids["error"].get("message"))
    json.dump(pend, open(os.path.join(AQUI, salida), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Comentarios sin responder:", len(pend))


def estadisticas(salida="estadisticas.json"):
    """Guarda estadisticas de FB (reels de la pagina) e IG (reels) por video, mas seguidores por dia."""
    page, tok, igu = env("META_PAGE_ID"), env("META_PAGE_TOKEN"), env("IG_USER_ID")
    def g(ruta, **q):
        try:
            return requests.get(f"https://graph.facebook.com/{GV}/{ruta}", params=dict(access_token=tok, **q), timeout=60).json()
        except requests.RequestException as err:
            return {"error": {"message": type(err).__name__}}
    def ins(d):
        if "error" in d:
            return {"error": d["error"].get("message", "")[:120]}
        v = lambda m: [(x.get("end_time", "")[:10], x.get("value")) for x in m.get("values", [])] if len(m.get("values", [])) > 1 else (m.get("values") or [{}])[-1].get("value")
        return {m["name"]: v(m) for m in d.get("data", [])}
    out = {"fb": [], "ig": [], "fb_pagina": {}, "ig_cuenta": {}}
    reels = g(f"{page}/video_reels", fields="id,description,created_time,length,post_id", limit=40)
    if "error" in reels:
        out["fb_error"] = reels["error"].get("message")
    for r in reels.get("data", []):
        d = dict(id=r["id"], fecha=r.get("created_time"), dur=r.get("length"), texto=(r.get("description") or "")[:50])
        d["insights"] = ins(g(f"{r['id']}/video_insights"))
        x = g(r["id"], fields="likes.summary(true).limit(0),comments.summary(true).limit(0)")
        d["likes"] = (x.get("likes") or {}).get("summary", {}).get("total_count")
        d["comentarios"] = (x.get("comments") or {}).get("summary", {}).get("total_count")
        out["fb"].append(d)
    out["fb_pagina"]["datos"] = g(page, fields="followers_count,fan_count")
    out["fb_pagina"]["diario"] = {m: ins(g(f"{page}/insights", metric=m, period="day", date_preset="last_14d"))
                                  for m in ("page_daily_follows_unique", "page_daily_unfollows_unique", "page_impressions_unique", "page_video_views", "page_post_engagements")}
    if igu:
        out["ig_cuenta"]["datos"] = g(igu, fields="followers_count,media_count")
        out["ig_cuenta"]["diario"] = ins(g(f"{igu}/insights", metric="follower_count,reach", period="day"))
        med = g(f"{igu}/media", fields="id,caption,timestamp,media_type,like_count,comments_count", limit=40)
        for m in med.get("data", []):
            d = dict(id=m["id"], fecha=m.get("timestamp"), tipo=m.get("media_type"), texto=(m.get("caption") or "")[:50],
                     likes=m.get("like_count"), comentarios=m.get("comments_count"))
            d["insights"] = ins(g(f"{m['id']}/insights", metric="reach,views,likes,comments,shares,saved,total_interactions,ig_reels_avg_watch_time,ig_reels_video_view_total_time"))
            out["ig"].append(d)
    json.dump(out, open(os.path.join(AQUI, salida), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Estadisticas guardadas:", len(out["fb"]), "FB,", len(out["ig"]), "IG")


def auto_respuestas(pend="comentarios-pendientes.json", ruta="respuestas.json"):
    """Agrega respuestas cortas de plantilla para los comentarios pendientes que aun no tienen respuesta escrita."""
    import random
    pl = ["¡Gracias por estar aquí! 🌙 ¿En tu región cómo la cuentan?",
          "¡Uy, qué bueno tenerte por acá! 👀 Cada noche a las 7 sale una leyenda nueva.",
          "¡Gracias! 🙌 Si conoces otra versión, cuéntanos, nos encanta leerlas.",
          "¡Bienvenido al monte! 🌿 ¿Cuál leyenda quieres que contemos después?",
          "¡Mil gracias! 🔥 Esta la contaban los abuelos de noche... ¿a ti te la contaron?"]
    pa = os.path.join(AQUI, pend); pr = os.path.join(AQUI, ruta)
    if not os.path.exists(pa):
        return
    res = json.load(open(pr, encoding="utf-8")) if os.path.exists(pr) else []
    ya = {r["id"] for r in res}
    n = 0
    for c in json.load(open(pa, encoding="utf-8")):
        if c["id"] not in ya:
            res.append(dict(red=c["red"], id=c["id"], respuesta=random.choice(pl), auto=True)); n += 1
    json.dump(res, open(pr, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("Respuestas automaticas agregadas:", n)


def responder(ruta="respuestas.json"):
    """respuestas.json: [{"red": "fb"|"ig", "id": "...", "respuesta": "..."}]; marca "hecho" al responder."""
    ruta = os.path.join(AQUI, ruta)
    if not os.path.exists(ruta):
        return
    tok = env("META_PAGE_TOKEN")
    lista = json.load(open(ruta, encoding="utf-8"))
    for r in lista:
        if r.get("hecho"):
            continue
        fin = "replies" if r["red"] == "ig" else "comments"
        x = requests.post(f"https://graph.facebook.com/{GV}/{r['id']}/{fin}",
                          data=dict(message=r["respuesta"], access_token=tok))
        if x.ok:
            r["hecho"] = True
        else:
            print("No se pudo responder", r["id"], x.text[:300])
    json.dump(lista, open(ruta, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


# ---------------- Calendario ----------------
def calendario(ruta):
    """Cada entrada: {"video", "meta", "canal", "redes": ["yt","fb","ig"], "hecho": {...}}.
    YouTube y Facebook se suben apenas haya entrada (quedan programados).
    Instagram se publica solo cuando ya pasó la fecha."""
    base = os.path.dirname(os.path.abspath(ruta))
    cal = json.load(open(ruta, encoding="utf-8"))
    for e in cal:
        hecho = e.setdefault("hecho", {})
        meta = json.load(open(os.path.join(base, e["meta"]), encoding="utf-8"))
        pie = os.path.join(AQUI, "pie.txt")  # texto fijo al final de cada descripción (ej. enlace del juego)
        if os.path.exists(pie):
            t = open(pie, encoding="utf-8").read().strip()
            if t and t not in meta["descripcion"]:
                meta["descripcion"] = meta["descripcion"].rstrip() + "\n\n" + t
        video = os.path.join(base, e["video"])
        ya = time.time() >= unix(meta["fecha"])
        try:
            if e.get("extras_pendientes") and hecho.get("yt"):
                extras_yt(e["canal"], hecho["yt"], meta, e.get("miniatura") and os.path.join(base, e["miniatura"]))
                e.pop("extras_pendientes")
            for d in list(e.get("borrar_yt", [])):
                r = requests.delete("https://www.googleapis.com/youtube/v3/videos", params={"id": d},
                                    headers={"Authorization": f"Bearer {yt_token(e['canal'])}"})
                print("YouTube duplicado borrado:", d, r.status_code)
                if r.status_code in (204, 404): e["borrar_yt"].remove(d)
            if e.get("reemplazar"):  # video cambiado: borra lo ya subido (aun no publicado) y lo vuelve a subir
                if ya:
                    print("No se reemplaza (ya salio):", e["video"]); e.pop("reemplazar")
                else:
                    if hecho.get("yt"):
                        r = requests.delete("https://www.googleapis.com/youtube/v3/videos", params={"id": hecho["yt"]},
                                            headers={"Authorization": f"Bearer {yt_token(e['canal'])}"})
                        print("YouTube borrado:", hecho.pop("yt"), r.status_code)
                    if hecho.get("fb"):
                        r = requests.delete(f"https://graph.facebook.com/{GV}/{hecho['fb']}", params={"access_token": env("META_PAGE_TOKEN")})
                        print("Facebook borrado:", hecho.pop("fb"), r.status_code)
                    e.pop("reemplazar")
            # Cuota YouTube ~6 subidas/dia: solo se sube lo que sale en los proximos 2,5 dias.
            if "yt" in e["redes"] and "yt" not in hecho and unix(meta["fecha"]) - time.time() < 60 * 3600:
                hecho["yt"] = yt(e["canal"], video, meta, e.get("miniatura") and os.path.join(base, e["miniatura"]))
            if "fb" in e["redes"] and "fb" not in hecho:
                hecho["fb"] = fb(video, meta)
            if "ig" in e["redes"] and "ig" not in hecho and ya:
                ig(video, meta, hecho.get("fb")); hecho["ig"] = True
        except requests.RequestException as err:
            import re
            txt = str(err) + " " + (err.response.text[:500] if getattr(err, "response", None) is not None else "")
            print("ERROR", e["video"], type(err).__name__, re.sub(r"access_token=[^&\s'\"]+", "access_token=***", txt))
        json.dump(cal, open(ruta, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


def _main():
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    cmd = a[0]
    if cmd == "autorizar-google": autorizar_google(a[1])
    elif cmd == "autorizar-meta": autorizar_meta()
    elif cmd == "yt-url": yt_url()
    elif cmd == "yt": yt(a[1], a[2], json.load(open(a[3], encoding="utf-8")),
                         a[5] if len(a) > 5 and a[4] == "--miniatura" else None)
    elif cmd == "fb": fb(a[1], json.load(open(a[2], encoding="utf-8")))
    elif cmd == "ig": ig(a[1], json.load(open(a[2], encoding="utf-8")))
    elif cmd == "calendario": calendario(a[1])
    elif cmd == "comentarios": comentarios()
    elif cmd == "responder": responder()
    elif cmd == "auto-respuestas": auto_respuestas()
    elif cmd == "estadisticas": estadisticas()
    else: sys.exit(__doc__)


if __name__ == "__main__":
    try:
        _main()
    except requests.RequestException as err:
        import re
        sys.exit("ERROR de conexion: " + type(err).__name__ + " " + re.sub(r"access_token=[^&\s'\"]+", "access_token=***", str(err))[:300])
