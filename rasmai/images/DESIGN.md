# The new image look: a jacket-first board

The images show a player's charts, and the charts already have art: their jackets. The board is built around them,
the way the community's best-50 boards are, and nothing else on it competes.

## Ground and ink

| Token | Value | Role |
|---|---|---|
| `--ground` | `#0e1530`, on a night-sky gradient | what everything sits on, dark so jackets and difficulty colours carry the colour |
| `--tile` | `#19213f` | a chart's info block |
| `--ink` | `#f4f1ea` | text and figures |
| `--muted` | `#a3acd0` | labels, second lines |
| `--rule` | `#323d6a` | hairlines between figures and under section headings |
| `--tier` | the chart's difficulty colour (`DIFFICULTY_STYLES`) | the frame round a jacket; the game's own convention |

No other colour is decoration. The rating plate keeps its band colour.

## The versions' marks

The two maimai versions the look comes from sit dimmed behind the board: CiRCLE PLUS's rings in pink, violet and cyan, and
MAGiCAL's magic circles in green, teal and gold. Each image gets one of four layouts at random (`BACKDROPS` in `posters.py`),
and each shows both versions:

| Class | Top | Bottom |
|---|---|---|
| none | concentric rings at the top right | the magic circle at the bottom left |
| `bg-chain` | five linked rings hanging from the top edge, each passing over one neighbour and under the other | the seal at the bottom right |
| `bg-seal` | the rim of a magic seal (a tick ring round eight overlapping circles) hanging from the top edge | the rings at the bottom left |
| `bg-ripple` | wide ripples spreading from the player's corner | the magic circle at the bottom right |

They are the only background art, all original geometry, and they stay behind the tiles. The bg- layouts keep the player's
name (the first 700px) and the headline figure (the last 300px) clear; the default rings sit behind the headline, which the
rating plate covers on the wide board. No bright centre sits in the head.

## Holidays

The developer page's holiday switch (off, auto by Japan's calendar, or one theme) redraws every board. A holiday puts
`body.holiday-<name>` on the page in place of a backdrop layout, and the last section of `rasmai.css` holds all five. Each one
changes the ground and its texture, the head, the frame round the rating plate, the section headings, the dividers, the tiles'
cut and the footer:

- Christmas: a wrapped gift. Evergreen knit, the head in cranberry paper under a gold ribbon, the plate on a gift tag, headings
  on ribbon ends, a twisted cord under the banner, tiles with gold piping and a line of stitches.
- Halloween: a carved pumpkin. Charred brown-black with a web in two corners, the head a dark slab on a pumpkin one, the plate
  in a lantern's toothed window, headings on torn labels, tiles with uneven corners on a hard shadow of their difficulty's colour.
- New Year: a New Year's card. White washi with gold flecks, mizuhiki cords tied under the head, the plate inside a vermilion
  seal, tiles as cards on a white mount with a seal for their number.
- Valentine: a letter. One ruled sheet with a scalloped foot holds the head and the banner, the plate sits on a label under a
  wax seal, and tiles are pictures mounted on white card.
- Tanabata: wishes on a line. A night in aizome navy, the indigo of Japanese dye, with stars and the Milky Way across the head,
  the icon and the plate hanging on threads, headings on paper strips, tiles rimmed in the five tanzaku papers with a punched hole.

A holiday also brings one display face, Latin only, for the player's name and the section headings: Cinzel,
Londrina Solid, Zen Antique, Playfair Display (italic) and Klee One, all under the Open Font License, kept with the site's faces in
`web/app/fonts`. Japanese falls through to the usual faces, and every figure stays in Zen Maru Gothic.

What a holiday leaves alone: the content and its order, the size and place of every box, the difficulty colours, the marks, the
digits of the rating plate and the plates' nameplates. The two paper themes, New Year and Valentine, are light, so their
jacket tiles keep the dark fade and light figures.

## Type

The site's faces, embedded by `markup.py`: Zen Kaku Gothic New for words (400, 700) and Zen Maru Gothic 900 for every
figure. Labels are sentence case and not letter-spaced. Sizes: name 54, section heading 30, figures 22 to 30, words 15 to 17.

## Layout

- Frame: at least 16:9, the shape of a screen. Boards are 2400×1350 and cards 1920×1080. A page with less to show keeps the
  frame with its footer at the bottom; one with more grows taller.
- Head: the player's icon, a small label naming the board over the player's name, and the headline figure on the right.
- Banner: the board's sums as figures on the ground, split by hairlines. No box round it.
- Sections: a heading and a short note on one line over a hairline, then the tiles. No coloured bands or washed panels.
- Tile: a little wider than tall (5:4), the jacket filling it inside a 4px border of its difficulty colour, so a board of 50 fits at 16:9.
  On the jacket, the place in the list at top left and the difficulty mark at top right. Over its lower part, on a dark
  fade, the title, then the score and the loud figure (rating, gain, chance) on one line, then the level, constant and marks.

## Signature

The difficulty-colour frame. It is how the game itself tells charts apart, so a board reads as maimai at a glance.

## Not used

Sparkles, confetti, bunting, ticket notches and tear lines, a cream outline on every element,
letter-spaced capital labels, key boxes explaining the marks.
