#!/usr/bin/env python3
"""
imgconv - Bildformat-Konverter fuer das Windows-Kontextmenue (Rechtsklick).

  python imgconv.py --install      Menue "Konvertieren zu" registrieren
                                   (nur aktueller Benutzer, kein Admin noetig)
  python imgconv.py --uninstall    Menue und Installationsordner wieder entfernen
  python imgconv.py <format> <datei> [<datei> ...]
                                   Konvertieren (wird vom Menue aufgerufen)

Formate: png, jpg, webp, gif, bmp, tiff, ico (+ avif, falls Pillow es kann)
Voraussetzung: Python 3.9+ und Pillow  ->  pip install pillow
"""
import os
import shutil
import sys
from pathlib import Path

APP_NAME = "ImageConvertMenu"
MENU_KEY = "ImgConvMenu"
MENU_LABEL = "Konvertieren zu"
INSTALL_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_NAME

# kurzer Name -> (Anzeigename, Dateiendung, Pillow-Format)
FORMATS = {
    "png": ("PNG", ".png", "PNG"),
    "jpg": ("JPG", ".jpg", "JPEG"),
    "webp": ("WebP", ".webp", "WEBP"),
    "gif": ("GIF", ".gif", "GIF"),
    "bmp": ("BMP", ".bmp", "BMP"),
    "tiff": ("TIFF", ".tiff", "TIFF"),
    "ico": ("ICO", ".ico", "ICO"),
    "avif": ("AVIF", ".avif", "AVIF"),
}

# Dateiendungen, bei denen das Menue erscheint -> zugehoeriger Formatname
SOURCE_EXTS = {
    ".png": "png", ".jpg": "jpg", ".jpeg": "jpg", ".jpe": "jpg", ".jfif": "jpg",
    ".webp": "webp", ".gif": "gif", ".bmp": "bmp", ".tif": "tiff", ".tiff": "tiff",
    ".ico": "ico", ".avif": "avif",
}

ANIMATION_TARGETS = {"gif", "webp", "png"}


# --------------------------------------------------------------------------
# Hilfsfunktionen
# --------------------------------------------------------------------------
def notify(text: str, error: bool = False) -> None:
    """Fehlermeldung als Dialog (pythonw hat keine Konsole)."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, "Bildkonverter", 0x10 if error else 0x40)
    else:
        print(text, file=sys.stderr if error else sys.stdout)


def avif_supported() -> bool:
    try:
        from PIL import features
        return bool(features.check("avif"))
    except Exception:
        return False


def available_formats() -> list[str]:
    return [f for f in FORMATS if f != "avif" or avif_supported()]


def unique_path(path: Path) -> Path:
    """Nie ueberschreiben: 'bild.webp' -> 'bild (1).webp' -> ..."""
    if not path.exists():
        return path
    n = 1
    while True:
        candidate = path.with_name(f"{path.stem} ({n}){path.suffix}")
        if not candidate.exists():
            return candidate
        n += 1


# --------------------------------------------------------------------------
# Konvertierung
# --------------------------------------------------------------------------
def prepare(img, fmt: str):
    """Modus/Transparenz ans Zielformat anpassen."""
    from PIL import Image, ImageOps

    img = ImageOps.exif_transpose(img)  # Handy-Fotos richtig drehen

    if fmt == "jpg":
        has_alpha = img.mode in ("RGBA", "LA") or (
            img.mode == "P" and "transparency" in img.info
        )
        if has_alpha:
            rgba = img.convert("RGBA")
            background = Image.new("RGB", rgba.size, (255, 255, 255))
            background.paste(rgba, mask=rgba.getchannel("A"))
            return background
        return img.convert("RGB")

    if img.mode not in ("RGB", "RGBA", "L", "LA"):
        has_alpha = img.mode == "P" and "transparency" in img.info
        return img.convert("RGBA" if has_alpha else "RGB")
    return img


def save_options(fmt: str) -> dict:
    if fmt == "jpg":
        return {"quality": 92, "optimize": True}
    if fmt == "webp":
        return {"quality": 90, "method": 4}
    if fmt == "png":
        return {"optimize": True}
    if fmt == "avif":
        return {"quality": 85}
    return {}


def save_ico(img, dst: Path) -> None:
    from PIL import Image

    img = img.convert("RGBA")
    side = max(img.size)
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(img, ((side - img.width) // 2, (side - img.height) // 2))
    if side > 256:
        canvas = canvas.resize((256, 256), Image.LANCZOS)
        side = 256
    sizes = [(s, s) for s in (16, 24, 32, 48, 64, 128, 256) if s <= side] or [(side, side)]
    canvas.save(dst, "ICO", sizes=sizes)


def convert(src: Path, fmt: str) -> Path:
    from PIL import Image, ImageSequence

    _label, ext, pil_format = FORMATS[fmt]
    dst = unique_path(src.with_suffix(ext))

    with Image.open(src) as img:
        animated = getattr(img, "is_animated", False) and fmt in ANIMATION_TARGETS

        if animated:
            frames, durations = [], []
            for frame in ImageSequence.Iterator(img):
                durations.append(frame.info.get("duration", 100))
                frames.append(prepare(frame.copy(), fmt))
            extra = {"disposal": 2} if fmt == "gif" else {}
            frames[0].save(
                dst, pil_format, save_all=True, append_images=frames[1:],
                duration=durations, loop=img.info.get("loop", 0),
                **save_options(fmt), **extra,
            )
        elif fmt == "ico":
            save_ico(prepare(img, fmt), dst)
        else:
            prepare(img, fmt).save(dst, pil_format, **save_options(fmt))

    return dst


# --------------------------------------------------------------------------
# Installation (Windows-Registry, HKCU -> kein Admin noetig)
# --------------------------------------------------------------------------
def _delete_tree(winreg, root, path: str) -> None:
    try:
        with winreg.OpenKey(root, path, 0, winreg.KEY_ALL_ACCESS) as key:
            while True:
                try:
                    sub = winreg.EnumKey(key, 0)
                except OSError:
                    break
                _delete_tree(winreg, root, rf"{path}\{sub}")
    except FileNotFoundError:
        return
    winreg.DeleteKey(root, path)


def _refresh_explorer() -> None:
    import ctypes
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)  # SHCNE_ASSOCCHANGED


def install() -> None:
    if sys.platform != "win32":
        sys.exit("Die Installation funktioniert nur unter Windows.")
    import winreg

    try:
        import PIL  # noqa: F401
    except ImportError:
        sys.exit("Pillow fehlt. Bitte zuerst installieren:  pip install pillow")

    # Skript an festen Ort kopieren, damit das Menue nicht bricht, wenn die Datei verschoben wird
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    target = INSTALL_DIR / "imgconv.py"
    if Path(__file__).resolve() != target.resolve():
        shutil.copy2(__file__, target)

    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")  # ohne Konsolenfenster
    if pythonw.exists():
        python = pythonw

    formats = available_formats()
    hkcu = winreg.HKEY_CURRENT_USER

    for ext, own_format in SOURCE_EXTS.items():
        if own_format == "avif" and "avif" not in formats:
            continue
        base = rf"Software\Classes\SystemFileAssociations\{ext}\shell\{MENU_KEY}"
        with winreg.CreateKeyEx(hkcu, base, 0, winreg.KEY_WRITE) as key:
            winreg.SetValueEx(key, "MUIVerb", 0, winreg.REG_SZ, MENU_LABEL)
            winreg.SetValueEx(key, "SubCommands", 0, winreg.REG_SZ, "")

        entries = [f for f in formats if f != own_format]  # nicht ins eigene Format
        for i, fmt in enumerate(entries):
            item = rf"{base}\shell\{i:02d}_{fmt}"
            with winreg.CreateKeyEx(hkcu, item, 0, winreg.KEY_WRITE) as key:
                winreg.SetValueEx(key, "MUIVerb", 0, winreg.REG_SZ, FORMATS[fmt][0])
            with winreg.CreateKeyEx(hkcu, item + r"\command", 0, winreg.KEY_WRITE) as key:
                cmd = f'"{python}" "{target}" {fmt} "%1"'
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, cmd)

    _refresh_explorer()
    print(f"Fertig. Installiert nach {INSTALL_DIR}")
    print("Rechtsklick auf ein Bild -> 'Konvertieren zu'. "
          "(Windows 11: zuerst 'Weitere Optionen anzeigen' bzw. Shift+F10)")


def uninstall() -> None:
    if sys.platform != "win32":
        sys.exit("Das funktioniert nur unter Windows.")
    import winreg

    for ext in SOURCE_EXTS:
        _delete_tree(winreg, winreg.HKEY_CURRENT_USER,
                     rf"Software\Classes\SystemFileAssociations\{ext}\shell\{MENU_KEY}")
    shutil.rmtree(INSTALL_DIR, ignore_errors=True)
    _refresh_explorer()
    print("Kontextmenue entfernt.")


# --------------------------------------------------------------------------
# Einstieg
# --------------------------------------------------------------------------
def main(argv: list[str]) -> None:
    if len(argv) >= 2 and argv[1] == "--install":
        return install()
    if len(argv) >= 2 and argv[1] == "--uninstall":
        return uninstall()

    if len(argv) < 3 or argv[1] not in FORMATS:
        notify(__doc__ or "Aufruf: imgconv.py <format> <datei>", error=True)
        return

    fmt = argv[1]
    errors = []
    for name in argv[2:]:
        src = Path(name)
        try:
            convert(src, fmt)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{src.name}: {exc}")

    if errors:
        notify("Konvertierung fehlgeschlagen:\n\n" + "\n".join(errors), error=True)


if __name__ == "__main__":
    main(sys.argv)
