"""Verified club crests and player portraits; never use AI or substitute art."""
from __future__ import annotations

from hashlib import sha256

from PIL import Image
import requests

from .matchup import _image_from_url

ROOT = "https://resources.premierleague.com"


class OfficialPlayerMedia:
    def __init__(self, session=None):
        self.session = session or requests.Session()
        self.portraits: dict[int, Image.Image | None] = {}
        self.crests: dict[int, Image.Image | None] = {}
        self._portrait_ids: dict[str, int] = {}

    def get(self, photo_code, team_code) -> tuple[Image.Image, Image.Image] | None:
        if type(photo_code) is not int or type(team_code) is not int or min(photo_code, team_code) <= 0:
            return None
        if team_code not in self.crests:
            self.crests[team_code] = self._first((
                f"{ROOT}/premierleague/badges/100/t{team_code}.png",
                f"{ROOT}/premierleague/badges/70/t{team_code}.png",
                f"{ROOT}/premierleague/badges/50/t{team_code}.png",
                f"{ROOT}/premierleague/badges/t{team_code}.png",
            ))
        crest = self.crests[team_code]
        if crest is None:
            return None
        if photo_code not in self.portraits:
            self.portraits[photo_code] = self._first((
                f"{ROOT}/premierleague25/photos/players/250x250/{photo_code}.png",
                f"{ROOT}/premierleague/photos/players/250x250/p{photo_code}.png",
                f"{ROOT}/premierleague25/photos/players/250x250/p{photo_code}.png",
                f"https://images.fantasy.premierleague.com/premierleague/photos/players/250x250/p{photo_code}.png",
                f"{ROOT}/premierleague25/photos/players/110x140/{photo_code}.png",
                f"{ROOT}/premierleague/photos/players/110x140/p{photo_code}.png",
            ), photo_code=photo_code)
        portrait = self.portraits[photo_code]
        return None if portrait is None else (portrait, crest)

    def _first(self, urls, *, photo_code=None):
        for url in urls:
            image = _image_from_url(self.session, url)
            if image is None or image.getbbox() is None:
                continue
            if photo_code is not None:
                # Prevent a generic CDN placeholder from being reused for
                # different players. The address must also match the official ID.
                digest = sha256(image.tobytes()).hexdigest()
                if self._portrait_ids.setdefault(digest, photo_code) != photo_code:
                    continue
            return image
        return None
