"""Deck builder & safe reshuffling for Muichiro Inline UNO."""

from __future__ import annotations

import random

from games.uno.cards import BLACK, get_theme


class Deck:
    """Manages drawing, shuffling, and automatic refill from discard history."""

    def __init__(self, theme: str = "classic") -> None:
        self.theme = theme
        self.cards: list[tuple[str, str]] = []
        self.discard: list[tuple[str, str]] = []
        self.build()

    def build(self) -> None:
        cards_cfg = get_theme(self.theme)["CARDS"]
        deck: list[tuple[str, str]] = [
            (color, value)
            for _ in range(2)
            for color in cards_cfg["COLORS"]
            for value in cards_cfg["VALUES"]
        ]
        for special in cards_cfg["SPECIALS"]:
            count = int(cards_cfg["SPECIALS_INFO"][special][0])
            for _ in range(count):
                deck.append((BLACK, special))
        self.cards = deck
        self.discard = []

    def shuffle(self) -> None:
        random.shuffle(self.cards)

    def _refill(self) -> None:
        """Reshuffle discard pile back into deck when exhausted."""
        if self.discard:
            recycled = list(self.discard)
            self.discard.clear()
            random.shuffle(recycled)
            self.cards.extend(recycled)
        else:
            # Ultimate safeguard if all cards are currently in players' hands.
            temp = Deck(self.theme)
            temp.shuffle()
            self.cards.extend(temp.cards)

    def discard_card(self, card: tuple[str, str] | None) -> None:
        if not card:
            return
        # Reset wild cards back to black when recycled into the deck.
        specials = get_theme(self.theme)["CARDS"]["SPECIALS"]
        if card[1] in specials and card[1] not in get_theme(self.theme)["CARDS"]["VALUES"]:
            self.discard.append((BLACK, card[1]))
        else:
            self.discard.append(card)

    def draw(self, amount: int = 1) -> list[tuple[str, str]]:
        drawn: list[tuple[str, str]] = []
        for _ in range(max(0, amount)):
            if not self.cards:
                self._refill()
            if not self.cards:
                break
            drawn.append(self.cards.pop(0))
        return drawn

    def pick_opening_card(self) -> tuple[str, str]:
        """Select a non-special opening card and keep it out of the draw pile."""
        specials = set(get_theme(self.theme)["CARDS"]["SPECIALS"])
        for idx, card in enumerate(self.cards):
            if card[0] != BLACK and card[1] not in specials:
                return self.cards.pop(idx)
        return self.draw(1)[0]
