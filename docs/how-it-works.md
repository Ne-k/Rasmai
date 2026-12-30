# How Rasmai picks charts

Rasmai scores a pick by the rating you'd gain once your best 50 is recounted, at a target you land about one time in four. Targets come from your own accuracy curve, play counts and score history, and never ask for a rank you haven't shown at that level. `challenge` shifts them: easier lands about half the time, balanced one in four, challenging one in six, and long shots one in ten for the biggest gain on the board.

How the model handles the harder cases:

- A best can be a dropped run: one or two plays that ended far under what you score at that level. The model doesn't take that as the chart's difficulty for you. It offers the chart again at what a first pass would land, and the pick says so. A chart you ground many times to the same low score counts as hard for you.
- The odds are the chance of one run landing the target, measured from how far your score moves between repeat plays of the same chart. How much charts differ from each other is a separate, larger number, and using it here made every rank look reachable. A chart you have played once carries more uncertainty than one you have ground.
- Expert and Master 13s are scored separately, since the same constant doesn't land the same on both.
- The curve is capped at what you've scored at your hardest level, so it can't promise a 13+ score off your 12+ results. New-chart searches reach up from your hardest S, so one failed 15 doesn't get a 12,000 player offered 15s.
- Each recorded play is checked against the prediction made before it. With 15+ plays the model corrects its own spread and centre. `/profile` shows how well it's been predicting you.

## Traits and pattern tags

Chart traits (streams, jacks, slides, tempo changes, note mix) come from [maiノーツ](https://mai-notes.com). The model fits all the tags together over your bests and recorded plays, with play count and difficulty held fixed. It names a trait once it beats what shuffled tags produce and keeps its sign in both halves of your own charts. Expect few confirmed traits at first; more plays sharpen it.

The Traits view also shows groups that lean one way but have not passed yet, marked as such, and lists the groups you play no differently from the rest. For each weak pattern it names charts in your own band to practice on. Only confirmed traits feed `/new focus:` and the picks.

You can also look the tags up yourself: `/chart` lists the patterns in a chart, and `/charts pattern:` finds the charts that have one.

maiノーツ has tagged about one chart in ten, nearly all Master and above. So Rasmai also measures each chart's note mix, tempo band and density, and marks those as measured. Where it has the chart's own notation it reads the notes for techniques the community has names for:

- trills on the spot, anchored on one button, across the screen, or over a slide
- jacks, streams and walks round the ring
- delayed slides, fans, slides fired from one spot, and a slide traced straight back

A measure has to rise with a chart's level, and run higher on the charts the editors did tag for it, before Rasmai names it.

## When it reads your scores

The first read starts in the background when you link your account. After that a command signs in, checks the profile and recent plays (a few seconds), and rebuilds from the stored copy unless a new play, play count or rating shows up. Rasmai does a full read when one does, when the stored copy is a month old, or on `/refresh`. If a read meets a song the chart database doesn't know, it fetches the database again, so a new song gets its constants the first time you play it.

`/settings history:true` reads your recent plays once a day so nothing falls off the 50-play list between commands, and `notify:true` DMs you what it found: new bests and a moved rating. During maintenance commands answer from the stored copy, and `/analyze` opens with what moved since your last read.

English titles and romaji come from [SilentBlue RemyWiki](https://silentblue.remywiki.com/), along with chart videos, unlock notes and area names. Search accepts either language: "telepathy" finds テレパシ. It also accepts the names people type instead of a title, so "+boy" finds `+♂`.
