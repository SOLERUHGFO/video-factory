import asyncio
import os
import subprocess

import edge_tts
import requests

TEXTE = (
    "Saviez-vous que les pieuvres ont trois coeurs ? "
    "Deux envoient le sang aux branchies, et le troisieme au reste du corps. "
    "Et quand une pieuvre nage, son coeur principal s'arrete. "
    "C'est pour ca qu'elles preferent ramper."
)
VOIX = "fr-FR-DeniseNeural"
RECHERCHE = "ocean"


async def faire_voix():
    await edge_tts.Communicate(TEXTE, VOIX).save("voix.mp3")


def telecharger_clip():
    cle = os.environ["PIXABAY_API_KEY"]
    r = requests.get(
        "https://pixabay.com/api/videos/",
        params={"key": cle, "q": RECHERCHE, "per_page": 3},
        timeout=30,
    )
    r.raise_for_status()
    tailles = r.json()["hits"][0]["videos"]
    url = (tailles.get("medium") or tailles.get("small") or tailles["tiny"])["url"]
    with open("clip.mp4", "wb") as f:
        f.write(requests.get(url, timeout=120).content)


def monter():
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-stream_loop", "-1", "-i", "clip.mp4",
            "-i", "voix.mp3",
            "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30",
            "-c:v", "libx264", "-crf", "20", "-preset", "medium",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", "-movflags", "+faststart",
            "sortie.mp4",
        ],
        check=True,
    )


asyncio.run(faire_voix())
telecharger_clip()
monter()
print("Video prete : sortie.mp4")
