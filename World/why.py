"""
Why -- look inside a person's head: their character, abilities, needs, goal, grudges and trust, how life has
changed them, and the choices they have made with their reasons (the Decision Engine).

    python why.py "Samantha Reed"         a person by name (any capitalization, or part of it)
    python why.py 1234                    a person by id
    python why.py Reed --dead             include the dead when searching
    python why.py "Samantha" --db other.db    read a different world database file

Read-only, and safe to run while run_world.py is running. Traits are hidden in the world itself; this tool is
the one place they are shown.
"""

import argparse
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))

import Data.Database.database as database_module
from Data.Simulation.clock import SEASON_BY_MONTH

LIST_AT_MOST = 12          # names listed when a search matches more than one person
DECISIONS_SHOWN = 10
GRUDGES_SHOWN = 6


def when(day):
    """'Year 3, Spring' for a world day."""
    if day is None:
        return "?"
    return f"Year {day // 360 + 1}, {SEASON_BY_MONTH[(day % 360) // 30 + 1]}"


def find(conn, wanted, dead):
    """The people this search names: an id, or part of a name (the living first)."""
    if wanted.isdigit():
        return conn.execute("SELECT * FROM npcs WHERE id = ?", (int(wanted),)).fetchall()
    rows = conn.execute(f"""SELECT * FROM npcs WHERE LOWER(name) LIKE ? {'' if dead else 'AND alive = 1'}
                            ORDER BY alive DESC, (LOWER(name) = ?) DESC, renown DESC, id""",
                        (f"%{wanted.lower()}%", wanted.lower())).fetchall()
    exact = [r for r in rows if r["name"].lower() == wanted.lower()]
    return exact if len(exact) == 1 else rows


def place(conn, npc):
    row = conn.execute("""SELECT c.name AS city, k.name AS kingdom, k.world_id FROM cities c JOIN kingdoms k ON k.id = c.kingdom_id
                          WHERE c.id = ?""", (npc["city_id"],)).fetchone()
    return row


def name_of(conn, npc_id):
    row = conn.execute("SELECT name, alive FROM npcs WHERE id = ?", (npc_id,)).fetchone()
    if not row:
        return "someone"
    return row["name"] + ("" if row["alive"] else " (dead)")


def target_name(conn, kind, target):
    from Data.NPCS.notables import house_name
    if kind == "npc":
        return name_of(conn, target)
    if kind == "house":
        return house_name(conn, target)
    row = conn.execute("SELECT name FROM kingdoms WHERE id = ?", (target,)).fetchone()
    return f"the kingdom of {row['name']}" if row else "a fallen kingdom"


def section(title):
    print(f"\n{title}")


def show(conn, npc):
    from Data.NPCS import personality, abilities, goals, notables, regard, decide

    npc = dict(npc)
    where = place(conn, npc)
    title = f"{npc['title']} " if npc["title"] else ""
    trade = npc["profession"] + (f" ({npc['class']})" if npc["class"] not in (None, "", "None") else "")
    print(f"{title}{npc['name']}  (#{npc['id']}{'' if npc['alive'] else ', dead'})")
    print(f"  {npc['age']}-year-old {npc['race']} {trade}"
          + (f", of {where['city']} in {where['kingdom']}" if where else ""))
    house = notables.house_of(conn, npc["id"])
    extra = []
    if house is not None:
        extra.append(notables.house_name(conn, house))
    if npc["alive"] and notables.is_notable(conn, npc["id"]):
        extra.append("a notable")
    if npc["renown"]:
        extra.append(f"renown {npc['renown']}")
    from Data.Quests.guild import describe as plate
    if plate(npc):
        extra.append(plate(npc))
    extra.append(f"{int(npc['gold'] or 0):,} gold")
    print("  " + ", ".join(extra))

    world_id = where["world_id"] if where else None
    if world_id is None or not personality.has_engine(conn, world_id):
        print("\n  This world was made before the Decision Engine: its people have no hidden mind to show.")
        print("  Start a new world to see why people choose what they choose.")
        return

    # character
    section("Character")
    print(f"  {personality.describe(npc)}")
    drift = personality.drift_of(npc)["traits"]
    cells = []
    for trait in personality.TRAITS:
        moved = drift.get(trait, 0)
        cells.append(f"{trait} {npc[trait]:+d}" + (f" ({moved:+d} by life)" if moved else ""))
    for i in range(0, len(cells), 4):
        print("  " + "   ".join(f"{c:<30}" for c in cells[i:i + 4]).rstrip())
    seen = personality.drift_of(npc)["seen"]
    if seen:
        print("  Shaped by: " + ", ".join(f"{event.replace('_', ' ')} (year {year + 1})" for event, year in
                                          sorted(seen.items(), key=lambda kv: kv[1])))

    # abilities
    section("Abilities")
    print(f"  {abilities.describe(abilities.of(npc))}")

    # needs
    if npc["alive"]:
        section("Needs")
        need = decide.needs(conn, npc)
        pressing = [f"{decide.NEED_WORDS[k]} ({v:.1f})" for k, v in need.items() if v > 0]
        print("  " + (", ".join(pressing) if pressing else "none pressing"))

    # goal
    section("Goal")
    print(f"  {goals.describe(conn, npc)}")

    # grievances held
    section("Grievances")
    held = [("npc", r["target_id"], r["amount"], r["reason"]) for r in conn.execute(
        "SELECT target_id, amount, reason FROM grievances WHERE holder_id = ? AND settled = 0 ORDER BY amount DESC",
        (npc["id"],))]
    held += [(r["target_kind"], r["target_id"], r["grievance"], r["reason"]) for r in conn.execute(
        "SELECT target_kind, target_id, grievance, reason FROM regard WHERE holder_id = ? AND grievance > 0", (npc["id"],))]
    held.sort(key=lambda g: -g[2])
    if held:
        for kind, target, amount, reason in held[:GRUDGES_SHOWN]:
            print(f"  {amount:5.0f}  against {target_name(conn, kind, target)}: {reason}")
    else:
        print("  none")
    against = conn.execute("""SELECT holder_id, amount, reason FROM grievances WHERE target_id = ? AND settled = 0
                              ORDER BY amount DESC LIMIT ?""", (npc["id"], GRUDGES_SHOWN)).fetchall()
    if against:
        print("  Held against them:")
        for r in against:
            print(f"  {r['amount']:5.0f}  by {name_of(conn, r['holder_id'])}: {r['reason']}")

    # trust
    section("Trust")
    ties = []
    kin = {r[0] for r in conn.execute(
        """SELECT id FROM npcs WHERE alive = 1 AND id != ? AND (id IN (?, ?, ?) OR spouse_id = ? OR parent_a_id = ? OR parent_b_id = ?)""",
        (npc["id"], npc["spouse_id"], npc["parent_a_id"], npc["parent_b_id"], npc["id"], npc["id"], npc["id"]))}
    earned = {(r["target_kind"], r["target_id"]): r["reason"] for r in conn.execute(
        "SELECT target_kind, target_id, reason FROM regard WHERE holder_id = ? AND trust != 0", (npc["id"],))}
    for target in kin:
        ties.append((regard.trust(conn, npc["id"], "npc", target), target_name(conn, "npc", target),
                     regard.tie(conn, npc["id"], target) or ""))
    for (kind, target), reason in earned.items():
        if kind == "npc" and (target in kin or not conn.execute("SELECT alive FROM npcs WHERE id = ?", (target,)).fetchone()[0]):
            continue
        ties.append((regard.trust(conn, npc["id"], kind, target), target_name(conn, kind, target), reason or ""))
    ties.sort(key=lambda t: -abs(t[0]))
    if ties:
        for value, who, why in ties[:8]:
            print(f"  {value:+5.0f}  {who}" + (f" ({why})" if why else ""))
    else:
        print("  no one in particular")

    # decisions
    section("Recent decisions")
    rows = conn.execute("SELECT * FROM decisions WHERE npc_id = ? ORDER BY day DESC, id DESC LIMIT ?",
                        (npc["id"], DECISIONS_SHOWN)).fetchall()
    if not rows:
        print("  none logged" + ("" if notables.is_notable(conn, npc["id"]) else " (only notables' decisions are logged)"))
    for r in rows:
        reasons = decide.describe([tuple(x) for x in json.loads(r["reasons"] or "[]") if abs(x[1]) >= decide.TRIFLING])
        about = f" ({r['about']})" if r["about"] else ""
        print(f"  {when(r['day'])}: {r['kind']}{about} -> {r['choice']}" + (f"\n      because: {reasons}" if reasons else ""))


def main():
    parser = argparse.ArgumentParser(description="Look inside a person's head: why they choose what they choose.")
    parser.add_argument("who", help="a person's name (or part of it), or their id")
    parser.add_argument("--dead", action="store_true", help="include the dead when searching by name")
    parser.add_argument("--db", help="path to a world database file (default: the usual world.db)")
    args = parser.parse_args()

    if args.db:
        database_module.DB_FILE = Path(args.db)
    if not Path(database_module.DB_FILE).exists():
        print(f"No world database found at {database_module.DB_FILE}. Run the world first.")
        return

    conn = database_module.get_connection()
    found = find(conn, args.who, args.dead)
    if not found:
        print(f"No one called '{args.who}'" + ("" if args.dead else " among the living (try --dead)") + ".")
        return
    if len(found) > 1:
        print(f"{len(found)} people match '{args.who}':")
        for npc in found[:LIST_AT_MOST]:
            where = place(conn, npc)
            role = npc["title"] or npc["profession"]
            print(f"  #{npc['id']:<7} {npc['name']:<28} {role:<12} {where['city'] if where else ''}"
                  + ("" if npc["alive"] else "  (dead)"))
        if len(found) > LIST_AT_MOST:
            print(f"  ... and {len(found) - LIST_AT_MOST} more. Give more of the name, or an id.")
        return
    show(conn, found[0])


if __name__ == "__main__":
    main()