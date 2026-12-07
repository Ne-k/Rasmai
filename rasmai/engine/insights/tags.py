from typing import Any, Dict, List, Tuple

from rasmai.engine.analysis import ChartRef


def chart_traits(chart: ChartRef) -> List[Tuple[str, str]]:
    """The attributes a chart is judged on: tempo, note count, era, genre, designer, chart type.

    What the chart's own notes say joins them: how long its holds run, how fast its slides travel,
    whether it keeps both hands working. That comes from parsing the chart rather than from anyone's
    tag, so it reaches every chart that has been read rather than the third of them somebody wrote
    about.

    :param chart: The chart being judged.
    :type chart: ChartRef
    :rtype: List[Tuple[str, str]]
    """
    traits: List[Tuple[str, str]] = [("type", "DX charts" if chart.chart_type == "dx" else "standard charts")]
    try:
        from rasmai.scraping import simai
        traits.extend(simai.chart_traits(chart.key))
    except Exception:            # the model must never fail because a chart would not parse
        pass
    # only the tails of tempo and density are named. A band holding a third of the game sits on the
    # player's own average by construction, so it can never say anything, and it takes a place on the
    # wheel that a trait with something to say would have had. These are the deciles and the quartiles
    # of every chart at level 12 and above.
    if chart.bpm > 0:
        if chart.bpm <= 130:
            traits.append(("tempo", "slow songs (under 130 BPM)"))
        elif chart.bpm >= 210:
            traits.append(("tempo", "very fast (over 210 BPM)"))
    if chart.notes > 0:
        if chart.notes < 620:
            traits.append(("density", "light charts (under 620 notes)"))
        elif chart.notes >= 890:
            traits.append(("density", "a lot of notes (890+)"))
    if chart.version:
        era = "maimai-era songs (before DX)" if chart.version < 20 else "DX to FESTiVAL songs" if chart.version < 24 else "BUDDiES and newer songs"
        traits.append(("era", era))
    if chart.genre:
        traits.append(("genre", chart.genre))
    if chart.designer:
        traits.append(("designer", f"charts by {chart.designer}"))
    return traits


# a chart page prints these in its own header, so the tag row does not repeat them
NOT_A_DEMAND = {"type", "era", "genre", "designer"}


def _read_traits(chart: ChartRef) -> List[Tuple[str, str]]:
    """What the chart's own notes say it asks for; empty when it has not been read."""
    try:
        from rasmai.scraping import simai
        return simai.chart_traits(chart.key)
    except Exception:
        return []


def trait_share(chart: ChartRef, label: str) -> float:
    """How much of a chart a measured trait takes up; 0 when the chart was not read or the trait is not a measured one."""
    try:
        from rasmai.scraping import simai
        return simai.chart_measure(chart.key, label)
    except Exception:
        return 0.0


def _editor_tags(chart: ChartRef) -> List[str]:
    """The pattern tags mai-notes' editors put on a chart, with their English gloss; empty when it has none or was never read."""
    try:
        from rasmai.scraping import mai_notes
        row = mai_notes.cached_facts().get(chart.key) or {}
        return [mai_notes.pattern_label(tag) for tag in row.get("g") or []]
    except Exception:
        return []


def chart_tags(chart: ChartRef) -> List[Dict[str, Any]]:
    """What a chart asks of you, for showing on its page: the editors' tags from mai-notes, then what the chart's own notes say.

    The note mix, tempo band and note density are measured from the chart itself, so nearly every
    chart has a row rather than the third of them an editor has written about. The editors' tags are
    shown and searchable but kept out of chart_traits, which feeds the player model: that is measured
    from the charts alone.

    :param chart: The chart being shown.
    :type chart: ChartRef
    :rtype: List[Dict[str, Any]]
    """
    read = {label for _dimension, label in _read_traits(chart)}
    tags = [{"dimension": "pattern", "label": label, "community": True, "read": False} for label in _editor_tags(chart)]
    tags += [{"dimension": dimension, "label": label,
              "community": dimension == "pattern" and label not in read, "read": label in read}
             for dimension, label in chart_traits(chart) if dimension not in NOT_A_DEMAND]
    tags.sort(key=lambda tag: not tag["community"])     # the editors' words lead, the measured ones follow
    return tags


NON_TECHNIQUE = {"notorious", "good to practice on", "a maimai standard", "one hard section", "hard throughout", "hard to score"}


# what a chart is rather than what it asks of the hands. These are still measured, because a
# charter's habits and an era's style soak up differences that would otherwise be blamed on a
# pattern, but a trait is only worth telling a player about if it is a skill they can work on,
# so none of them are ever named on the wheel or in the lists.
NOT_A_SKILL = {"type", "era", "genre", "designer"}


def _is_technique(dimension: str, label: str) -> bool:
    """Whether a tag says something about play rather than about fame or difficulty shape."""
    if dimension != "pattern":
        return True
    try:
        from rasmai.scraping.mai_notes import english_label
        gloss = english_label(label)
    except Exception:
        gloss = label
    return gloss not in NON_TECHNIQUE and label not in NON_TECHNIQUE
