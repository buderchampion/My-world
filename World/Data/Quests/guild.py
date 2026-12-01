# The Adventurers' Guild (piece 3a). Every adventurer is registered at their town's tavern, which keeps the
# Guild's register and its quest board, and wears a plate of their rank at the neck:
#
#   1 Copper   2 Iron   3 Steel   4 Bronze   5 Silver   6 Gold   7 Mithril
#
# Rank is earned by merit: each quest done is worth its danger grade (MERIT_FOR), and the higher ranks also
# want renown (RENOWN_FOR) -- and Mithril a great deed besides (DEED_FOR). Folk who sign on for one job are not
# registered. The board grades every quest by danger when it is taken (grade_of): errands 1, escorts 2, a
# lair by the hit dice in it, a dragon 7. The Guild lets a party take a quest at most RANK_REACH above its
# leader's rank, and keeps GUILD_CUT of every reward for the tavern-keeper who keeps the register.
#
# When the Guild first opens its books in a world (a new world, or an older one on its next start), the
# adventurers already about are ranked by level (PLACEMENT); everyone after starts at Copper.

RANKS = ("Copper", "Iron", "Steel", "Bronze", "Silver", "Gold", "Mithril")
MERIT_FOR = (0, 3, 10, 25, 50, 100, 200)          # merit needed for each rank, Copper first
RENOWN_FOR = {6: 10, 7: 30}                       # Gold must be a champion; Mithril a name feared across the realm
DEED_FOR = {7: 6}                                 # Mithril: a quest of grade 6 or more done
RANK_REACH = 1                                    # a party may take a quest this many grades above its leader's rank
GUILD_CUT = 0.10
ANNOUNCED = 5                                     # promotion to Silver and above is news in town...
CHRONICLED = 6                                    # ...to Gold and above, the chronicle's
LAIR_GRADES = ((4, 1), (10, 2), (20, 3), (40, 4), (80, 5))   # (hit dice in all, grade): beyond 80, grade 6
ERRAND_GRADE = 1
ESCORT_GRADE = 2
DRAGON_GRADE = 7
PLACEMENT = ((2, 1), (4, 2), (6, 3), (8, 4), (10, 5))        # (level up to, rank): beyond level 10, Gold


def rank_name(rank):
    return RANKS[max(1, min(len(RANKS), rank or 1)) - 1]


def grade_of(kind, foes_fn=None):
    """A quest's danger grade on the board: 1 (a few goblins) to 7 (a dragon)."""
    if kind == "Dragon":
        return DRAGON_GRADE
    if kind == "Escort":
        return ESCORT_GRADE
    if foes_fn is None or foes_fn is False:
        return ERRAND_GRADE
    hit_dice = sum(max(1, f.hit_dice or 1) for f in foes_fn())
    for most, grade in LAIR_GRADES:
        if hit_dice <= most:
            return grade
    return 6


def may_lead(rank, grade):
    """True if an adventurer of this rank may lead a party on a quest of this grade."""
    return grade <= (rank or 1) + RANK_REACH


def level_of(conn, npc_id):
    """An adventurer's level: their best fighting or class skill (Swordsmanship carries quest experience)."""
    row = conn.execute("SELECT MAX(level) FROM npc_skills WHERE npc_id = ?", (npc_id,)).fetchone()
    return (row[0] or 1) if row else 1


def placed(conn, npc):
    """The rank an adventurer already about is given when the Guild first opens its books: by level, and no
    higher than their renown allows."""
    level = level_of(conn, npc["id"])
    rank = 6
    for most, r in PLACEMENT:
        if level <= most:
            rank = r
            break
    while rank > 1 and (npc["renown"] or 0) < RENOWN_FOR.get(rank, 0):
        rank -= 1
    return rank


def open_books(conn, world_id):
    """Register every unregistered adventurer: the first time in a world, ranked by level; after, at Copper.
    Returns how many were registered."""
    from Data.Government.edicts import today
    founded = conn.execute("SELECT guild_founded FROM worlds WHERE id = ?", (world_id,)).fetchone()[0]
    rows = conn.execute(
        """SELECT n.* FROM npcs n JOIN cities c ON c.id = n.city_id JOIN kingdoms k ON k.id = c.kingdom_id
           WHERE k.world_id = ? AND n.alive = 1 AND n.profession = 'Adventurer' AND n.guild_rank IS NULL""",
        (world_id,)).fetchall()
    for npc in rows:
        rank = placed(conn, npc) if founded is None else 1
        conn.execute("UPDATE npcs SET guild_rank = ?, guild_merit = ?, guild_deed = 0 WHERE id = ?",
                     (rank, MERIT_FOR[rank - 1], npc["id"]))
    if founded is None:
        conn.execute("UPDATE worlds SET guild_founded = ? WHERE id = ?", (today(conn, world_id), world_id))
    return len(rows)


def credit(conn, world_id, npc_ids, grade):
    """A quest of this grade done: each registered survivor earns its merit, and may rise in rank. Returns the
    promotions [(npc id, new rank)]."""
    risen = []
    for npc_id in npc_ids:
        row = conn.execute("SELECT * FROM npcs WHERE id = ?", (npc_id,)).fetchone()
        if not row or row["guild_rank"] is None:
            continue                                   # signed on for the one job: no plate, no merit
        merit = (row["guild_merit"] or 0) + grade
        deed = max(row["guild_deed"] or 0, grade)
        rank = row["guild_rank"]
        while rank < len(RANKS) and merit >= MERIT_FOR[rank] and (row["renown"] or 0) >= RENOWN_FOR.get(rank + 1, 0) \
                and deed >= DEED_FOR.get(rank + 1, 0):
            rank += 1
        conn.execute("UPDATE npcs SET guild_merit = ?, guild_deed = ?, guild_rank = ? WHERE id = ?", (merit, deed, rank, npc_id))
        if rank > row["guild_rank"]:
            risen.append((npc_id, rank))
            announce(conn, world_id, row, rank)
    return risen


def announce(conn, world_id, npc, rank):
    """Promotion to Silver and above is news in town; to Gold and above, the chronicle's."""
    if rank < ANNOUNCED:
        return
    from Data.Quests.adventure import _event, _chronicle
    from Data.Combat.nemesis import display_name
    city = conn.execute("SELECT id, name, kingdom_id FROM cities WHERE id = ?", (npc["city_id"],)).fetchone()
    if not city:
        return
    who = display_name(conn, npc["id"])
    event_id = _event(conn, "Renown", f"The Guild at {city['name']} gave {who} a plate of {rank_name(rank).lower()}.",
                      city_id=city["id"], kingdom_id=city["kingdom_id"])
    if rank >= CHRONICLED:
        _chronicle(conn, world_id, city["kingdom_id"], f"Guild Rank ({rank_name(rank).lower()})",
                   {"champion": who, "city": city["name"]}, (npc["id"], rank), event_id)


def leader_first(candidates, grade, taken):
    """The party's candidates with the strongest who may lead this grade first (registered, free); None if no one
    may lead it. Others of any rank may follow a qualified leader."""
    leaders = [c for c in candidates if not c[2] and c[0]["id"] not in taken and may_lead(c[0]["guild_rank"], grade)]
    if not leaders:
        return None
    lead = leaders[0]
    return [lead] + [c for c in candidates if c is not lead]


def guild_cut(conn, city_id, gold):
    """The Guild keeps GUILD_CUT of a reward for the tavern-keeper who keeps the register (the first tavern of the
    town with a keeper; with none, the town's purse). Returns what is left for the party."""
    if gold <= 0:
        return gold
    cut = round(gold * GUILD_CUT, 2)
    keeper = conn.execute("""SELECT owner_id FROM buildings WHERE city_id = ? AND type = 'Tavern' AND owner_id IS NOT NULL
                             ORDER BY id LIMIT 1""", (city_id,)).fetchone()
    if keeper:
        conn.execute("UPDATE npcs SET gold = gold + ? WHERE id = ?", (cut, keeper[0]))
    else:
        conn.execute("UPDATE cities SET wealth = wealth + ? WHERE id = ?", (cut, city_id))
    return gold - cut


def describe(npc):
    """'Steel plate, 14 merit' -- for the why tool."""
    if "guild_rank" not in npc.keys() or npc["guild_rank"] is None:
        return None
    return f"{rank_name(npc['guild_rank'])} plate, {npc['guild_merit'] or 0} merit"