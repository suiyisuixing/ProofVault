import re
from dataclasses import dataclass
from typing import Literal
from unicodedata import normalize

from pydantic import Field

from app.schemas import WireModel


YEAR = re.compile(r"(?<!\d)20\d{2}(?!\d)年?")
EDITION = re.compile(r"第\s*[0-9零一二三四五六七八九十百]+\s*届")
RANK = re.compile(r"(?P<scope>全国|省级|市级|校级)?(?P<rank>特等|一等|二等|三等|优胜|优秀)奖$")


def exact_key(value: str) -> str:
    return "".join(char for char in normalize("NFKC", value).casefold() if char.isalnum())


def token(pattern: re.Pattern, text: str) -> str:
    match = pattern.search(text)
    return exact_key(match[0].removesuffix("年")) if match else ""


@dataclass(frozen=True)
class AwardScope:
    event: str = ""
    edition: str = ""
    year: str = ""
    track: str = ""

    def matches(self, observed: "AwardScope") -> bool:
        if not self.event or not observed.event:
            return False
        given, seen = (normalize("NFKC", scope.event) for scope in (self, observed))
        if exact_key(YEAR.sub("", EDITION.sub("", given))) != exact_key(YEAR.sub("", EDITION.sub("", seen))):
            return False
        for expected, actual in (
            (token(EDITION, self.edition + " " + given), token(EDITION, observed.edition + " " + seen)),
            (token(YEAR, self.year + " " + given + " " + self.edition),
             token(YEAR, seen + " " + observed.edition + " " + observed.year)),
            (exact_key(self.track), exact_key(observed.track)),
        ):
            if expected and expected != actual:
                return False
        return True

    @property
    def explicit_division(self) -> bool:
        return bool(self.track and (self.edition or self.year or YEAR.search(self.event) or EDITION.search(self.event)))


class AwardFinding(WireModel):
    event: str
    edition: str = ""
    year: str = ""
    track: str = ""
    tier: str
    institution: str = ""
    people: list[str] = Field(default_factory=list)
    state: Literal["final", "provisional"]
    evidence: list[str] = Field(default_factory=list)
    anchor: str = ""
    exclusive_rank: bool = False

    @property
    def scope(self) -> AwardScope:
        return AwardScope(self.event, self.edition, self.year, self.track)


def different_rank(claim: str, official: str) -> bool:
    expected, actual = RANK.fullmatch(claim), RANK.fullmatch(official)
    return bool(expected and actual and expected["scope"] == actual["scope"] and expected["rank"] != actual["rank"])
