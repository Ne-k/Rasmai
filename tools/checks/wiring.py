import ast
import importlib
import re
import subprocess
import sys

from tools.checks import ROOT, check, python_files


@check("no undefined names, shadowed definitions or repeated keys")
def _pyflakes():
    # this is what catches a name that only fails when the line runs, which no import test reaches
    result = subprocess.run([sys.executable, "-m", "pyflakes", "rasmai", "tools", "dev.py"],
                            cwd=str(ROOT), capture_output=True, text=True)
    if "No module named" in result.stderr:
        return ["pyflakes is not installed: pip install pyflakes"]
    ignore = ("imported but unused", "unable to detect undefined names", "'from .* import \\*' used")
    return [line for line in result.stdout.splitlines() if line.strip() and not any(skip in line for skip in ignore)]


@check("every module imports")
def _imports():
    problems = []
    for path in sorted((ROOT / "rasmai").rglob("*.py")):
        if path.name in ("__init__.py", "__main__.py"):
            continue
        module = str(path.relative_to(ROOT).with_suffix("")).replace("\\", ".").replace("/", ".")
        try:
            importlib.import_module(module)
        except Exception as error:
            problems.append(f"{module}: {type(error).__name__}: {error}")
    return problems


@check("the Docker image downloads the Chromium of the Playwright the bot runs on")
def _playwright_pin():
    pin = re.search(r"^playwright==(\S+)", (ROOT / "requirements.txt").read_text(encoding="utf-8"), re.M)
    image = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    if not pin or re.findall(r"^ARG PLAYWRIGHT=(\S+)", image, re.M) != [pin.group(1)] or re.search(r"playwright==\d", image):
        return ["the Dockerfile's PLAYWRIGHT is not the version requirements.txt pins, so the bot would find no Chromium to draw with"]
    return []


@check("starting the bot fills the command tree")
def _commands():
    # An empty tree once told Discord to delete every command, because the import that registers
    # them read as unused and was removed. This runs the real start-up path in a clean interpreter
    # and never imports the commands itself, so it fails if setup_hook stops filling the tree.
    script = """
import asyncio, sys
sys.path.insert(0, %r)
from rasmai.bot import core
async def _skip_sync():
    pass
core.sync_commands_if_changed = _skip_sync
asyncio.run(core.setup_hook())
print("NAMES:" + ",".join(sorted(c.name for c in core.bot.tree.get_commands())))
"""
    result = subprocess.run([sys.executable, "-c", script % str(ROOT)], cwd=str(ROOT),
                            capture_output=True, text=True)
    line = next((l for l in result.stdout.splitlines() if l.startswith("NAMES:")), None)
    if line is None:
        return [f"start-up did not reach the command tree: {result.stderr.strip().splitlines()[-1:] or result.stdout}"]
    names = [n for n in line[len("NAMES:"):].split(",") if n]
    problems = []
    if not names:
        return ["start-up left the command tree empty: syncing that would delete every registered command"]
    if len(names) < 20:
        problems.append(f"only {len(names)} commands registered, expected the full set")
    for wanted in ("analyze", "plan", "session", "new", "chart", "charts", "recent", "wrapped", "area", "refresh", "login"):
        if wanted not in names:
            problems.append(f"/{wanted} is missing from the tree")
    # folded into other commands: a stray registration means an old module came back
    for gone in ("song", "level", "lastplay", "traits"):
        if gone in names:
            problems.append(f"/{gone} is registered again; it was folded into /chart, /charts, /recent and the results view")
    from rasmai.bot.builders.results import ResultsView
    if "traits" not in {key for key, _label in ResultsView.MODES}:
        problems.append("the results view has no Traits mode, so traits are unreachable")
    duplicates = {n for n in names if names.count(n) > 1}
    if duplicates:
        problems.append(f"the same name is registered twice: {sorted(duplicates)}")
    return problems


@check("no component sends more defaults than Discord allows")
def _components():
    # a select may pre-select at most max_values options; sending two is a 400 that only shows at runtime
    import discord
    from rasmai.bot.builders.results import ResultsView, NEW_LEVELS
    problems = []
    for mode in ("analyze", "plan", "session", "new", "profile", "traits"):
        for difficulty in (None, "master"):
            for level in [None] + list(NEW_LEVELS)[:3]:
                for focus in (None, "weak", "strong"):
                    view = ResultsView(1, mode, difficulty=difficulty, level=level, focus=focus)
                    for item in view.controls:
                        if isinstance(item, discord.ui.Select):
                            chosen = [option for option in item.options if option.default]
                            if len(chosen) > item.max_values:
                                problems.append(
                                    f"{mode} difficulty={difficulty} level={level} focus={focus}: "
                                    f"{len(chosen)} defaults but max_values={item.max_values}")
                            if len(item.options) > 25:
                                problems.append(f"{mode}: a select holds {len(item.options)} options, the cap is 25")
    return problems[:5]


@check("a list that would make a card long keeps its first rows in view and puts the rest under a bar that says what it holds, buttons and all, and a short one stays whole")
def _long_lists():
    import discord
    from rasmai.bot.ui import cards, components
    problems = []

    def built(rows, **options):
        box = cards.card(0, "List", "two lines")
        kept = cards.listing(box, rows, **{"after": 2, **options})
        bars = [item for item in box.children if isinstance(item, components.Collapsible)]
        return kept, len(box.children) - 1 - len(bars), bars, box
    two = "`1` a title\n-# its figures"
    for rows, options, seen, label in (
            ([two] * 6, {}, 6, None),                                   # 14 lines with the heading: whole
            ([two] * 7, {}, 7, None),                                   # a bar would hide two lines
            ([two] * 12, {}, 6, "6 more"),
            (["**New**\n" + "x\n" * 16, "**Old**\n" + "x\n" * 16], {}, 1, "Old"),
            (["**[t](https://example.com)**\n" + "x\n" * 16] * 2, {}, 1, "1 more"),        # a bar draws no markdown, so no link goes in it
            (["**" + "n" * 60 + "**\n" + "x\n" * 16] * 3, {}, 1, "2 more"),              # nor more than its 100 characters
            ([two] * 5, {"show": 1, "label": "More plays"}, 1, "More plays"),
            ([two] * 2, {"show": 0}, 0, "2 more"),
            (["[t](https://example.com/" + "x" * 90 + ")"] * 12, {}, 12, None)):     # a link's address takes no room on screen
        kept, shown, bars, box = built(rows, **options)
        if (kept, shown, bars[0].label if bars else None) != (len(rows), seen, label) or len(bars) > 1 or any(bar.expanded for bar in bars):
            problems.append(f"{len(rows)} rows with {options} gave {shown} in view of {kept} and {[bar.label for bar in bars]}, not {seen} and {label}")
        named = len(rows) - seen == 1 and rows[-1].startswith(f"**{label}**\n")       # a bar over one named row says the name itself
        if sum(words.count("\n") + 1 for words in rows) - named != sum(item.content.count("\n") + 1 for item in components.walk(box) if isinstance(item, discord.ui.TextDisplay)) - 2:
            problems.append(f"{len(rows)} rows with {options}: a line was lost or said twice")
    button = lambda: discord.ui.Button(label="Song", url="https://example.com")
    kept, shown, bars, box = built([(two, button()) for _ in range(9)])
    if sum(isinstance(item, discord.ui.Button) for item in bars[0].walk_children()) != 9 - shown:
        problems.append("the rows under a bar lost their buttons with room to spare")
    for after in range(0, 40):
        kept, _shown, _bars, box = built([(two, button()) for _ in range(12)], after=after)
        if kept and sum(1 for _ in components.walk(box)) + 1 + after > cards.COMPONENTS_MAX:
            problems.append(f"with {after} components to come the list overfilled the message")
    return problems


@check("a song's card keeps a button for every chart it has, whatever else is on it")
def _song_buttons():
    import asyncio
    import discord
    from rasmai.bot.builders.charts import song
    from rasmai.bot.ui import cards, components
    from rasmai.engine.analysis import ChartRef
    kept = {name: getattr(song, name) for name in ("_resolve_song", "_song_card", "song_page", "jacket_file", "unlock_text", "song_record", "_song_chart_line")}
    problems = []

    async def run():
        for count in range(1, 14):
            refs = [ChartRef("Song", "dx" if n % 2 else "std", "master", 13.0, "13", 500, "maimai", "x", "c.png", 26) for n in range(count)]
            for official in (None, "abc"):
                for wiki in ("", "https://w/x"):
                    for unlock in ("", "play it once"):
                        async def none(*_a, **_k):
                            return None

                        async def page(*_a):
                            return {"page": "", "videos": {("", "official"): official} if official else {}, "unlock": []}
                        song._resolve_song, song._song_card, song.song_page = lambda *_a: ("Song", refs, None), none, page
                        song.jacket_file, song.unlock_text = lambda *_a: discord.File(__file__, filename="j.png"), lambda *_a: unlock
                        song.song_record, song._song_chart_line = lambda *_a: {"wiki_url": wiki}, lambda *_a, **_k: "a chart\n-# its score"
                        _, _files, view = await song.build_song_details(None, "Song", 1)
                        parts = list(components.walk(view))
                        there = sum(opener in parts for opener in view.openers)
                        if there != count or len(parts) > cards.COMPONENTS_MAX:
                            problems.append(f"{count} charts, video {official}, wiki {bool(wiki)}, unlock {bool(unlock)}: {there} buttons, {len(parts)} components")
    try:
        asyncio.run(run())
    finally:
        for name, own in kept.items():
            setattr(song, name, own)
    return problems


@check("the components discord.py does not know are written as Discord documents them, counted, and answered")
def _new_components():
    import asyncio, types
    import discord
    from discord.ui.view import ViewStore
    from rasmai.bot.ui import cards, components
    from rasmai.bot.ui.views import OwnerOnlyLayout
    problems = []
    pressed = []

    async def tick(interaction):
        pressed.append(cards.PRESSED.get())
    button = discord.ui.Button(label="Tick")
    button.callback = tick
    link, action = components.MenuAction("Watch", url="https://example.com/v"), components.MenuAction.of(button)
    menu = components.OverflowMenu(link, action)
    if link.to_component_dict() != {"type": 26, "label": "Watch", "disabled": False, "style": 3, "url": "https://example.com/v"}:
        problems.append(f"a link entry was written as {link.to_component_dict()}: a link carries a url and no custom_id")
    if action.to_component_dict() != {"type": 26, "label": "Tick", "disabled": False, "style": 1, "custom_id": action.custom_id} or not 1 <= len(action.custom_id) <= 100:
        problems.append(f"an entry that is answered was written as {action.to_component_dict()}")
    if menu.to_component_dict() != {"type": 25, "groups": [{"components": [link.to_component_dict(), action.to_component_dict()]}]}:
        problems.append(f"a menu was written as {menu.to_component_dict()}")
    box = cards.card(0x123456, "Song", thumbnail="attachment://jacket.webp", size=components.MEDIUM)
    if box.to_component_dict()["components"][0]["accessory"].get("size") != 2 or "size" in cards.card(0, "Song", thumbnail="attachment://j.webp").to_component_dict()["components"][0]["accessory"]:
        problems.append("a sized thumbnail does not carry its size, or one with none carries one")
    cards.fold(box, "How to unlock", "-# play it once")
    folded = box.to_component_dict()["components"][-1]
    if folded != {"type": 24, "items": [{"label": "How to unlock", "expanded": False, "components": [{"type": 10, "content": "-# play it once"}]}]}:
        problems.append(f"a folded part was written as {folded}")
    if box.content_length() != len("## Song") + len("-# play it once"):
        problems.append("the words in a folded part are not counted in the card's text")
    # the card's section, heading and thumbnail, the folded part and its text: five, and the row, its button, the menu and its two entries: five more
    before = sum(1 for _ in components.walk(box))
    cards.controls(box, discord.ui.Button(label="Song"), menu)
    row = box.to_component_dict()["components"][-1]
    if row["type"] != 1 or [part["type"] for part in row["components"]] != [2, 25]:
        problems.append(f"a menu does not sit in a row beside a button: {row}")
    if (before, sum(1 for _ in components.walk(box))) != (5, 10):
        problems.append(f"a card's components were counted as {before} and then {sum(1 for _ in components.walk(box))}: a folded part's text and a menu's entries count")
    full = cards.card(0, "List")
    cards.controls(full, discord.ui.Button(label="a"), components.OverflowMenu(*(components.MenuAction(str(n), url="https://example.com") for n in range(8))))
    # 39 places, less the card's text and the row with its button, menu and eight entries: 27 rows keep a component each and a 28th makes them share one
    if cards.listing(full, ["row"] * 27, after=0, show=27) != 27 or sum(1 for _ in components.walk(full)) != 39:
        problems.append(f"a list under a menu of eight was given {sum(1 for _ in components.walk(full)) - 12} components, not the 27 left of the 40")

    async def run():
        view = OwnerOnlyLayout(7, timeout=60)
        view.add_item(box)
        store = ViewStore(None)
        store.add_view(view, 99)
        found = store._views[99].get((26, action.custom_id))
        if found is not action or any(key[1] == "" for key in store._views[99]):
            return ["an entry that is answered is not where a press on it is looked up, or a link entry is"]
        user = types.SimpleNamespace(id=7)
        interaction = types.SimpleNamespace(message=types.SimpleNamespace(id=99), user=user, data={"component_type": 26, "custom_id": action.custom_id})
        import rasmai.bot.commands.dev as dev
        was, dev.turned_away = dev.turned_away, lambda *_a: asyncio.sleep(0, False)
        try:
            store.dispatch_view(26, action.custom_id, interaction)
            await asyncio.sleep(0.05)
        finally:
            dev.turned_away = was
        if pressed != [view]:
            return [f"a press on a menu entry ran its callback {len(pressed)} times, or not through its view's check"]
        # the message as Discord sends it back holds types discord.py drops; the buttons beside them must still be found
        store.update_from_message(99, view.to_components())
        view.disable()
        if not action.disabled or not link.disabled or (2, view.children[0].children[-1].children[0].custom_id) not in store._views[99]:
            return ["a view with a menu loses its button when its message is read back, or its entries stay live once it times out"]
        return []
    problems += asyncio.run(run())
    return problems


@check("no annotation names something defined further down its own file")
def _forward_refs():
    """Python 3.12 evaluates annotations when a def is executed; 3.14 defers them.

    A signature that names a class defined later in the same file therefore runs here and fails on
    the version CI uses, so the local sweep has to reproduce the older reading rather than trust it.
    """
    problems = []
    for path in python_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError:
            continue                      # the compile check reports these on its own
        defined_at = {}
        for index, node in enumerate(tree.body):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                defined_at.setdefault(node.name, index)
            elif isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        defined_at.setdefault(target.id, index)
        for index, node in enumerate(tree.body):
            for inner in ast.walk(node):
                if not isinstance(inner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                pieces = [arg.annotation for arg in inner.args.args + inner.args.kwonlyargs if arg.annotation]
                if inner.returns is not None:
                    pieces.append(inner.returns)
                for piece in pieces:
                    for name in {n.id for n in ast.walk(piece) if isinstance(n, ast.Name)}:
                        later = defined_at.get(name)
                        if later is not None and later > index:
                            problems.append(f"{path}: {inner.name}() is annotated with {name}, which this file only defines further down")
    return sorted(set(problems))


@check("with no admin configured the developer page and /notice answer nobody")
def _no_admin_by_default():
    # a fork that never sets MAIMAI_ADMIN_ID must not inherit anyone as admin. Run in a clean
    # interpreter with the variable blank, so this process's config is left as it was.
    script = """
import sys
sys.path.insert(0, %r)
from rasmai import config
from rasmai.web.dashboard.admin import is_admin
import rasmai.bot.commands.notice
from rasmai.bot.core import bot
names = [c.name for c in bot.tree.get_commands()]
for guild in bot.tree._guild_commands:
    names += [c.name for c in bot.tree.get_commands(guild=__import__("discord").Object(id=guild))]
print("RESULT:", repr(config.ADMIN_USER_ID), is_admin("178277628522921984"), is_admin("1"), is_admin(""), "notice" in names)
"""
    env = {**__import__("os").environ, "MAIMAI_ADMIN_ID": "", "MAIMAI_CONTROL_GUILD_ID": "123"}
    result = subprocess.run([sys.executable, "-c", script % str(ROOT)], cwd=str(ROOT), env=env,
                            capture_output=True, text=True)
    line = next((l for l in result.stdout.splitlines() if l.startswith("RESULT:")), None)
    if line is None:
        return [f"could not load the config with no admin: {result.stderr.strip().splitlines()[-1:]}"]
    if line != "RESULT: '' False False False False":
        return [f"an unconfigured deployment has an admin or a /notice: {line}"]
    return []


@check("/wrapped is in Discord and in /help while Wrapped is open, and gone from both the rest of the year")
def _wrapped_season():
    import asyncio
    import pathlib
    import tempfile
    import types

    import rasmai.bot.commands  # noqa: F401  registers the tree, as setup_hook does
    from rasmai.bot import core
    from rasmai.bot.commands.account import help_command

    kept = core.open_year, core.DATABASE_PATH, core.bot.tree.sync, core.discord_holds_the_tree
    said, synced, problems = [], [], []

    async def sync(**_scope):
        synced.append("wrapped" in [c.name for c in core.bot.tree.get_commands()])
        return []

    async def holds():
        return True

    async def send(view=None, **_options):
        said.append(str(view.to_components()))
    core.DATABASE_PATH, core.bot.tree.sync, core.discord_holds_the_tree = pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3", sync, holds
    try:
        for year in (2026, 2026, 0, 0, 2027):
            core.open_year = lambda _day, year=year: year
            before = len(synced)
            asyncio.run(core.sync_commands_if_changed())
            asyncio.run(help_command.callback(types.SimpleNamespace(response=types.SimpleNamespace(send_message=send))))
            there = core.bot.tree.get_command("wrapped") is not None
            if there != bool(year) or ("/wrapped" in said[-1]) != bool(year) or "/area" not in said[-1] or "/progress" not in said[-1]:
                problems.append(f"open for {year}: in the tree {there}, in /help {'/wrapped' in said[-1]}")
            if synced[before:] and synced[-1] != bool(year):
                problems.append("Discord was sent the other season's commands")
        if [value for n, value in enumerate(synced) if n == 0 or value != synced[n - 1]] != [True, False, True]:
            problems.append(f"the turns of the season were not sent to Discord: {synced}")
    finally:
        core.open_year, core.DATABASE_PATH, core.bot.tree.sync, core.discord_holds_the_tree = kept
    return problems


@check("a restart re-syncs when Discord's commands differ from the tree, whatever the saved fingerprint says")
def _discord_drift():
    import asyncio
    import types

    import discord
    from discord.app_commands.installs import AppCommandContext, AppInstallationType

    import rasmai.bot.commands  # noqa: F401  registers the tree, as setup_hook does
    from rasmai.bot import core

    tree = core.bot.tree
    ours = list(tree.get_commands())
    everywhere = (AppInstallationType(guild=True, user=True), AppCommandContext(guild=True, dm_channel=True, private_channel=True))

    def held(command, installs=None):
        return types.SimpleNamespace(
            name=command.name,
            allowed_installs=installs or (command.allowed_installs if command.allowed_installs is not None else tree.allowed_installs),
            allowed_contexts=command.allowed_contexts if command.allowed_contexts is not None else tree.allowed_contexts)

    stray = types.SimpleNamespace(name="stray", allowed_installs=everywhere[0], allowed_contexts=everywhere[1])
    cases = [
        ("Discord holds exactly the tree", [held(c) for c in ours], True),
        ("one command is missing from Discord", [held(c) for c in ours[1:]], False),
        ("Discord holds one the tree no longer has", [held(c) for c in ours] + [stray], False),
        ("a command lost its account install", [held(ours[0], AppInstallationType(guild=True, user=False))] + [held(c) for c in ours[1:]], False),
    ]

    def answering(commands):
        async def fetch(*, guild=None):
            return commands
        return fetch

    async def down(*, guild=None):
        raise discord.HTTPException(types.SimpleNamespace(status=500, reason="down"), "down")

    problems = []
    try:
        for label, remote, expected in cases:
            tree.fetch_commands = answering(remote)
            if asyncio.run(core.discord_holds_the_tree()) is not expected:
                problems.append(f"{label}: expected {expected}")
        tree.fetch_commands = down
        if asyncio.run(core.discord_holds_the_tree()) is not True:
            problems.append("when Discord cannot be asked the saved fingerprint should be trusted, not a sync forced on every restart")
    finally:
        tree.__dict__.pop("fetch_commands", None)
    return problems


@check("every results and chart page offers the DX NET favorites page, on the song's genre and the player's site; a player who turned "
       "favorites on gets a button or menu in its place and no link, and no row holds more than five buttons")
def _favorites():
    import pathlib, tempfile
    import discord
    from rasmai.bot.builders.charts.details import favorites_url
    from rasmai.bot.builders.charts.views import SongDetailsView, SongView
    from rasmai.bot.builders.results import ResultsView
    from rasmai.engine.analysis import ChartRef
    from rasmai.storage.db import connection as store, favorites_agree
    problems = []
    if favorites_url("intl", "maimai") != "https://maimaidx-eng.com/maimai-mobile/home/userOption/favorite/updateMusic/#scroll_point_5":
        problems.append(f"the link for a maimai song on the international site was {favorites_url('intl', 'maimai')}")
    if not favorites_url("jp", "東方Project").startswith("https://maimaidx.jp/") or not favorites_url("jp", "東方Project").endswith("#scroll_point_3"):
        problems.append(f"the link for a Japan account was {favorites_url('jp', '東方Project')}")
    if "#" in favorites_url("intl", "宴会場") or "#" in favorites_url("intl"):
        problems.append("a genre the page has no anchor for, or no genre, still got one")

    def controls(view):
        if isinstance(view, ResultsView):
            return view.controls
        # the chart page's video and favorite are entries of the menu that ends its row of actions
        return view.charts + view.actions + view.more.actions if isinstance(view, SongView) else view.links + view.openers

    def rows(view):
        # the results controls keep the rows they are given; a chart page's chart buttons wrap five to a row and the row of actions under them may not
        if not isinstance(view, ResultsView):
            return {"actions": len(view.actions) if isinstance(view, SongView) else len(view.links)}
        counts = {}
        for item in view.controls:
            counts[item.row] = counts.get(item.row, 0) + (5 if isinstance(item, discord.ui.Select) else 1)
        return counts
    refs = [ChartRef("Song", "dx", difficulty, 12.0, "12", 500, "maimai", "x", "c.png", 26) for difficulty in ("basic", "advanced", "expert", "master", "remaster")]
    played = [{"played": False}] * 5

    def views():
        return (("the chart page with a last play", SongView(1, "Song", refs, played, 0, last_play=3, region="jp")),
                ("the song page with a video and a wiki page", SongDetailsView(1, "Song", refs, played, official="abc", wiki_url="https://w/x", region="intl")),
                *((f"the {mode} results", ResultsView(1, mode, region="intl", picks=[("Song", 5), ("Other", 2)]))
                  for mode in ("analyze", "plan", "session", "new", "profile", "traits")))
    was, store.DATABASE_PATH = store.DATABASE_PATH, pathlib.Path(tempfile.mkdtemp()) / "t.sqlite3"
    store._database_ready = False
    try:
        for agreed in (False, True):
            if agreed:
                favorites_agree("1")
            for name, view in views():
                who = name + (" for a player who turned favorites on" if agreed else "")
                counts = rows(view)
                if any(n > 5 for n in counts.values()):
                    problems.append(f"{who} has a row with more than five buttons: {counts}")
                links = [item.url for item in controls(view) if getattr(item, "label", None) == "Favorites on DX NET"]
                adds = [item for item in controls(view)
                        if getattr(item, "label", None) == "Add or remove favorite" or "Add picks to favorites" in (getattr(item, "label", None), getattr(item, "placeholder", None))]
                wanted = "profile" not in name and "traits" not in name
                if bool(links) != (wanted and not agreed) or bool(adds) != (wanted and agreed):
                    problems.append(f"{who} has {len(links)} favorites links and {len(adds)} controls that add a favorite")
                if links and "chart page" in name and (not links[0].startswith("https://maimaidx.jp/") or not links[0].endswith("#scroll_point_5")):
                    problems.append(f"the chart page's link was {links[0]}, not the Japan site on the maimai genre")
                if agreed and wanted and "results" in name and isinstance(adds[0], discord.ui.Select) == ("new" in name):
                    problems.append(f"{who} should offer a menu of the page's picks, or on /new, where every row is taken, one button")
                if agreed and adds and isinstance(adds[0], discord.ui.Select) and (adds[0].max_values != 2 or [o.label for o in adds[0].options] != ["Song", "Other"]):
                    problems.append(f"{who} does not list the page's picks, any number of them at once")
        for mode in ("analyze", "new"):
            if any("Add picks to favorites" in (getattr(item, "label", None), getattr(item, "placeholder", None))
                   for item in ResultsView(1, mode, region="intl").controls):
                problems.append(f"a {mode} results page with no picks offers a control that adds nothing")
    finally:
        store.DATABASE_PATH = was
        store._database_ready = False
    return problems
