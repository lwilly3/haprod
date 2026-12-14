"""Les identités éditoriales prises en charge par le studio des chroniques."""

DEFAULT_IDENTITY = "onde"
IDENTITY_NAMES = {"onde": "L’Onde", "atlas": "Atlas", "repere": "Repère", "cahier": "Cahier"}


def identity_id(value: object) -> str | None:
    return value if isinstance(value, str) and value in IDENTITY_NAMES else None


def resolve_identity(value: object = None) -> str:
    return identity_id(value) or DEFAULT_IDENTITY


def photo_size(file: str | None) -> tuple[int, int] | None:
    """Dimensions affichées d'une image locale lisible (l'orientation de l'appareil comprise)."""
    if not file:
        return None
    from PIL import Image

    try:
        with Image.open(file) as photo:
            width, height = photo.size
            rotated = photo.getexif().get(274) in (5, 6, 7, 8)
            photo.verify()
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return None
    return (height, width) if rotated else (width, height)


def approved_photo_size(file: str | None, image: dict) -> tuple[int, int] | None:
    """Dimensions affichées d'une photo locale dont le studio a vérifié la provenance."""
    licensed_web = image.get("web") and image.get("license") and image.get("credit") and image.get("page")
    if not (image.get("own") or licensed_web):
        return None
    return photo_size(file)


def has_documentary_photo(unit: dict) -> bool:
    """Photo lisible du sujet, issue de nos sites ou validée sur Commons."""
    image = unit.get("image") or {}
    return not image.get("illustration") and approved_photo_size(unit.get("image_file"), image) is not None
