"""Fabrique une video verticale de ~30 s : script Gemini, voix, clips Pixabay, sous-titres."""
import asyncio
import json
import os
import random
import re
import subprocess
import time

import edge_tts
import requests

# ---------- Reglages (tu peux les changer) ----------
SUJET = os.environ.get("SUJET", "").strip() or "un fait surprenant sur les animaux marins"
AVIS = os.environ.get("AVIS", "").strip()  # ta phrase perso, ajoutee a la fin
MODELE = os.environ.get("MODELE_GEMINI", "").strip() or "gemini-flash-latest"
VOIX = os.environ.get("VOIX", "").strip() or random.choice(
    ["fr-FR-DeniseNeural", "fr-FR-HenriNeural"]
)
LARGEUR, HAUTEUR, FPS = 1080, 1920, 30
MOTS_PAR_LIGNE = 3
PAUSE_FIN_SCENE = 0.25  # secondes de respiration apres chaque phrase


def lancer(cmd):
    subprocess.run(cmd, check=True)


def duree(fichier):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", fichier],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(out.strip())


# ---------- 1. Le script, ecrit par Gemini ----------
def demander_script():
    consigne = f"""Tu ecris le script d'une video verticale de 30 secondes en francais sur ce sujet : {SUJET}.
Regles :
- 5 scenes, 80 mots au total environ, phrases courtes et orales.
- Scene 1 : une accroche qui donne envie de rester (question ou fait choquant).
- Scenes 2 a 4 : des informations exactes et verifiables. N'invente rien.
- Scene 5 : une conclusion ou une ouverture.
- Pas d'emoji, pas de hashtag dans les phrases.
- "mots_cles" : 2 ou 3 mots en ANGLAIS pour chercher un clip video libre de droits qui illustre la scene.
- "source" : le nom d'une source serieuse ou on peut verifier le fait principal.
Reponds uniquement avec ce JSON :
{{"titre": "...", "description": "...", "hashtags": ["...", "..."], "source": "...",
 "scenes": [{{"texte": "...", "mots_cles": "..."}}]}}"""
    modeles = [MODELE, "gemini-flash-latest", "gemini-flash-lite-latest"]
    modeles = list(dict.fromkeys(modeles))  # sans doublons
    r = None
    for modele in modeles:
        for essai in range(1, 4):
            try:
                r = requests.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{modele}:generateContent",
                    headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
                    json={
                        "contents": [{"parts": [{"text": consigne}]}],
                        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.9},
                    },
                    timeout=150,
                )
            except requests.exceptions.RequestException as e:
                print(f"Gemini ({modele}) essai {essai}/3 : {type(e).__name__}")
                time.sleep(10)
                continue
            if r.status_code == 200:
                break
            print(f"Gemini ({modele}) essai {essai}/3 : code {r.status_code} {r.text[:200]}")
            if r.status_code in (400, 401, 403, 404):
                break  # inutile de reessayer ce modele
            time.sleep(15)
        if r is not None and r.status_code == 200:
            break
    if r is None or r.status_code != 200:
        raise SystemExit("Gemini ne repond pas apres plusieurs essais. Relance dans quelques minutes.")
    texte = r.json()["candidates"][0]["content"]["parts"][0]["text"]
    texte = re.sub(r"^```(?:json)?|```$", "", texte.strip(), flags=re.M).strip()
    data = json.loads(texte)
    if isinstance(data, list):  # certains modeles renvoient une liste
        if data and isinstance(data[0], dict) and "scenes" in data[0]:
            data = data[0]
        elif data and isinstance(data[0], dict) and "texte" in data[0]:
            data = {"titre": SUJET, "description": "", "hashtags": [], "source": "", "scenes": data}
        else:
            raise SystemExit(f"Reponse Gemini inattendue : {texte[:300]}")
    if not isinstance(data, dict) or not data.get("scenes"):
        raise SystemExit("Gemini n'a renvoye aucune scene.")
    data["scenes"] = [
        {"texte": str(sc["texte"]), "mots_cles": str(sc.get("mots_cles") or SUJET)}
        for sc in data["scenes"] if isinstance(sc, dict) and sc.get("texte")
    ]
    if not data["scenes"]:
        raise SystemExit("Gemini n'a renvoye aucune scene exploitable.")
    if AVIS:
        data["scenes"].append({"texte": AVIS, "mots_cles": "person thinking"})
    return data


# ---------- 2. La voix ----------
async def faire_voix(texte, fichier):
    await edge_tts.Communicate(texte, VOIX, rate="+6%").save(fichier)


# ---------- 3. Les clips Pixabay ----------
def chercher_clip(mots_cles, deja_pris):
    for requete in (mots_cles, mots_cles.split()[0], "nature"):
        r = requests.get(
            "https://pixabay.com/api/videos/",
            params={"key": os.environ["PIXABAY_API_KEY"], "q": requete, "per_page": 20},
            timeout=30,
        )
        r.raise_for_status()
        hits = [h for h in r.json().get("hits", []) if h["id"] not in deja_pris]
        random.shuffle(hits)
        for h in hits[:10]:
            for taille in ("large", "medium", "small"):
                url = h["videos"].get(taille, {}).get("url")
                if url:
                    deja_pris.add(h["id"])
                    return url
    raise SystemExit(f"Aucun clip Pixabay trouve pour : {mots_cles}")


def telecharger(url, fichier):
    with requests.get(url, stream=True, timeout=180) as r:
        r.raise_for_status()
        with open(fichier, "wb") as f:
            for morceau in r.iter_content(1024 * 256):
                f.write(morceau)


# ---------- 4. Les sous-titres (format ASS, mot actif en jaune) ----------
def temps_ass(t):
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def nettoyer(mot):
    return mot.replace("{", "").replace("}", "").replace("\\", "").upper()


def sous_titres_scene(texte, debut, fin):
    mots = [nettoyer(m) for m in texte.split() if nettoyer(m)]
    if not mots:
        return []
    poids = [len(m) + 1 for m in mots]
    total = sum(poids)
    utile = fin - debut - PAUSE_FIN_SCENE
    bornes, t = [], debut
    for p in poids:
        d = utile * p / total
        bornes.append((t, t + d))
        t += d
    lignes = []
    for i in range(0, len(mots), MOTS_PAR_LIGNE):
        groupe = range(i, min(i + MOTS_PAR_LIGNE, len(mots)))
        for actif in groupe:
            morceaux = []
            for j in groupe:
                if j == actif:
                    morceaux.append("{\\c&H00FFFF&}" + mots[j] + "{\\c&HFFFFFF&}")
                else:
                    morceaux.append(mots[j])
            lignes.append(
                f"Dialogue: 0,{temps_ass(bornes[actif][0])},{temps_ass(bornes[actif][1])},"
                f"Base,,0,0,0,,{' '.join(morceaux)}"
            )
    return lignes


def ecrire_ass(dialogues):
    entete = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {LARGEUR}
PlayResY: {HAUTEUR}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Base,DejaVu Sans,86,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,2,60,60,520,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    with open("sous-titres.ass", "w", encoding="utf-8") as f:
        f.write(entete + "\n".join(dialogues) + "\n")


# ---------- 5. Le montage ----------
def monter_scene(i, clip, voix, longueur):
    lancer([
        "ffmpeg", "-y", "-loglevel", "error",
        "-stream_loop", "-1", "-i", clip,
        "-i", voix,
        "-filter_complex",
        f"[0:v]scale={LARGEUR}:{HAUTEUR}:force_original_aspect_ratio=increase,"
        f"crop={LARGEUR}:{HAUTEUR},fps={FPS},setsar=1[v];"
        "[1:a]aresample=44100,apad[a]",
        "-map", "[v]", "-map", "[a]", "-t", f"{longueur:.3f}",
        "-c:v", "libx264", "-crf", "17", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        f"scene{i}.mp4",
    ])


def assembler(nb_scenes):
    with open("liste.txt", "w") as f:
        for i in range(nb_scenes):
            f.write(f"file 'scene{i}.mp4'\n")
    lancer(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0",
            "-i", "liste.txt", "-c", "copy", "assemble.mp4"])
    lancer([
        "ffmpeg", "-y", "-loglevel", "error", "-i", "assemble.mp4",
        "-vf", "subtitles=sous-titres.ass",
        "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
        "-c:v", "libx264", "-crf", "18", "-preset", "slow", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        "sortie.mp4",
    ])


def main():
    print(f"Sujet : {SUJET} | voix : {VOIX} | modele : {MODELE}")
    data = demander_script()
    scenes = data["scenes"]
    deja_pris, dialogues, debut = set(), [], 0.0

    for i, sc in enumerate(scenes):
        voix = f"voix{i}.mp3"
        asyncio.run(faire_voix(sc["texte"], voix))
        longueur = duree(voix) + PAUSE_FIN_SCENE
        clip = f"clip{i}.mp4"
        telecharger(chercher_clip(sc["mots_cles"], deja_pris), clip)
        monter_scene(i, clip, voix, longueur)
        dialogues += sous_titres_scene(sc["texte"], debut, debut + longueur)
        debut += longueur
        print(f"Scene {i + 1}/{len(scenes)} ok ({longueur:.1f} s)")

    ecrire_ass(dialogues)
    assembler(len(scenes))

    with open("infos.json", "w", encoding="utf-8") as f:
        json.dump(
            {"titre": data.get("titre"), "description": data.get("description"),
             "hashtags": data.get("hashtags"), "source_a_verifier": data.get("source"),
             "scenes": [s["texte"] for s in scenes], "duree_totale_s": round(debut, 1)},
            f, ensure_ascii=False, indent=2,
        )
    print(f"Video prete : sortie.mp4 ({debut:.1f} s)")


if __name__ == "__main__":
    main()
