"""
Populate RelateDB with a toy Harry Potter knowledge graph (entity names and relations only).

    python seed_harry_potter.py            # create/complete ./harry_potter.rl (idempotent)
    python seed_harry_potter.py --reset    # delete all nodes first
    python seed_harry_potter.py --export web/harry_potter.cypher   # write a script for the browser demo

Run BEFORE kg_server.py (RelateDB allows one writer process per store).
"""
from __future__ import annotations

import argparse
import os

import relate
from dotenv import load_dotenv

load_dotenv()

ENTITIES = [  # (name, label)
    # Core
    ("Harry Potter", "Wizard"), ("Hermione Granger", "Wizard"),
    ("Ron Weasley", "Wizard"), ("Draco Malfoy", "Wizard"),
    ("Albus Dumbledore", "Wizard"),
    # Family & friends
    ("James Potter", "Wizard"), ("Lily Potter", "Wizard"),
    ("Ginny Weasley", "Wizard"), ("Arthur Weasley", "Wizard"),
    ("Molly Weasley", "Wizard"), ("Fred Weasley", "Wizard"),
    ("George Weasley", "Wizard"), ("Lucius Malfoy", "Wizard"),
    ("Narcissa Malfoy", "Wizard"), ("Bellatrix Lestrange", "Wizard"),
    ("Sirius Black", "Wizard"), ("Neville Longbottom", "Wizard"),
    ("Luna Lovegood", "Wizard"), ("Rubeus Hagrid", "Wizard"),
    # Conflict
    ("Voldemort", "Wizard"), ("Severus Snape", "Wizard"),
    ("Peter Pettigrew", "Wizard"), ("Cedric Diggory", "Wizard"),
    ("Dobby", "Creature"), ("Nagini", "Creature"), ("Dementor", "Creature"),
    # World structure
    ("Gryffindor", "House"), ("Slytherin", "House"),
    ("Hufflepuff", "House"), ("Ravenclaw", "House"),
    ("Dumbledore's Army", "Organization"),
    ("Expecto Patronum", "Spell"), ("Expelliarmus", "Spell"),
    ("Hogwarts", "Location"),
]

# (source, relation, target) or (source, relation, target, {properties})
RELATIONS = [
    # --- Houses & school ---
    *[(n, "MEMBER_OF_HOUSE", "Gryffindor") for n in [
        "Harry Potter", "Hermione Granger", "Ron Weasley", "Albus Dumbledore", "James Potter",
        "Lily Potter", "Ginny Weasley", "Fred Weasley", "George Weasley", "Sirius Black",
        "Neville Longbottom", "Peter Pettigrew", "Rubeus Hagrid"]],
    *[(n, "MEMBER_OF_HOUSE", "Slytherin") for n in [
        "Draco Malfoy", "Severus Snape", "Voldemort", "Bellatrix Lestrange", "Lucius Malfoy"]],
    ("Cedric Diggory", "MEMBER_OF_HOUSE", "Hufflepuff"),
    ("Luna Lovegood", "MEMBER_OF_HOUSE", "Ravenclaw"),
    *[(a, "PART_OF", "Hogwarts") for a in ["Gryffindor", "Slytherin", "Hufflepuff", "Ravenclaw"]],
    *[(n, "STUDIES_AT", "Hogwarts") for n in [
        "Harry Potter", "Hermione Granger", "Ron Weasley", "Draco Malfoy", "Neville Longbottom",
        "Luna Lovegood", "Ginny Weasley", "Cedric Diggory"]],
    *[(n, "TEACHES_AT", "Hogwarts") for n in ["Albus Dumbledore", "Severus Snape", "Rubeus Hagrid"]],
    # --- Dumbledore's Army & spells ---
    *[(n, "MEMBER_OF", "Dumbledore's Army") for n in [
        "Harry Potter", "Hermione Granger", "Ron Weasley", "Neville Longbottom",
        "Luna Lovegood", "Ginny Weasley"]],
    ("Dumbledore's Army", "HEADQUARTERED_AT", "Hogwarts"),
    ("Harry Potter", "MASTERS", "Expecto Patronum"),
    ("Hermione Granger", "MASTERS", "Expecto Patronum"),
    ("Harry Potter", "MASTERS", "Expelliarmus"),
    ("Expecto Patronum", "EFFECTIVE_AGAINST", "Dementor"),

    # --- FAMILY ---
    ("Harry Potter", "CHILD_OF", "James Potter"), ("Harry Potter", "CHILD_OF", "Lily Potter"),
    *[(n, "CHILD_OF", p) for n in ["Ron Weasley", "Ginny Weasley", "Fred Weasley", "George Weasley"]
      for p in ["Arthur Weasley", "Molly Weasley"]],
    ("Draco Malfoy", "CHILD_OF", "Lucius Malfoy"), ("Draco Malfoy", "CHILD_OF", "Narcissa Malfoy"),
    ("James Potter", "MARRIED_TO", "Lily Potter"),
    ("Arthur Weasley", "MARRIED_TO", "Molly Weasley"),
    ("Lucius Malfoy", "MARRIED_TO", "Narcissa Malfoy"),
    ("Harry Potter", "MARRIED_TO", "Ginny Weasley"),
    ("Ron Weasley", "MARRIED_TO", "Hermione Granger"),
    ("Ron Weasley", "SIBLING_OF", "Ginny Weasley"), ("Ron Weasley", "SIBLING_OF", "Fred Weasley"),
    ("Ron Weasley", "SIBLING_OF", "George Weasley"), ("Fred Weasley", "SIBLING_OF", "George Weasley"),
    ("Narcissa Malfoy", "SIBLING_OF", "Bellatrix Lestrange"),
    ("Sirius Black", "COUSIN_OF", "Bellatrix Lestrange"),
    ("Sirius Black", "COUSIN_OF", "Narcissa Malfoy"),
    ("Sirius Black", "GODFATHER_OF", "Harry Potter"),

    # --- FRIENDSHIP & RIVALRY ---
    ("Harry Potter", "FRIEND_OF", "Ron Weasley"), ("Harry Potter", "FRIEND_OF", "Hermione Granger"),
    ("Ron Weasley", "FRIEND_OF", "Hermione Granger"), ("Harry Potter", "FRIEND_OF", "Neville Longbottom"),
    ("Harry Potter", "FRIEND_OF", "Luna Lovegood"), ("Harry Potter", "FRIEND_OF", "Rubeus Hagrid"),
    ("Neville Longbottom", "FRIEND_OF", "Luna Lovegood"),
    ("James Potter", "FRIEND_OF", "Sirius Black"), ("Lily Potter", "FRIEND_OF", "Severus Snape"),
    ("Draco Malfoy", "ENEMY_OF", "Harry Potter"), ("Harry Potter", "ENEMY_OF", "Voldemort"),

    # --- KILLINGS (property `book` = book number; `period` for backstory) ---
    ("Voldemort", "KILLED", "Lily Potter", {"period": "before book 1"}),
    ("Voldemort", "KILLED", "James Potter", {"period": "before book 1"}),
    ("Peter Pettigrew", "KILLED", "Cedric Diggory", {"book": 4}),
    ("Bellatrix Lestrange", "KILLED", "Sirius Black", {"book": 5}),
    ("Severus Snape", "KILLED", "Albus Dumbledore", {"book": 6}),
    ("Bellatrix Lestrange", "KILLED", "Dobby", {"book": 7}),
    ("Nagini", "KILLED", "Severus Snape", {"book": 7}),
    ("Molly Weasley", "KILLED", "Bellatrix Lestrange", {"book": 7}),
    ("Neville Longbottom", "KILLED", "Nagini", {"book": 7}),
    ("Harry Potter", "DEFEATED", "Voldemort",
     {"book": 7, "note": "the curse rebounds on Voldemort"}),
]


def q(s: str) -> str:
    """Safe Cypher string literal (escapes backslash and single quote)."""
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def lit(v) -> str:
    """Cypher literal for a simple property value."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return q(str(v))


def cypher_script() -> list[str]:
    """List of Cypher statements (one per element) that build the graph."""
    stmts = ["CREATE CONSTRAINT entity_name IF NOT EXISTS FOR (e:Entity) REQUIRE e.name IS UNIQUE"]
    for name, label in ENTITIES:
        stmts.append(f"MERGE (e:Entity {{name: {q(name)}}}) SET e:`{label}`")
    for rel in RELATIONS:
        s, r, t = rel[:3]
        props = rel[3] if len(rel) > 3 else {}
        sets = "".join(f" SET x.{k} = {lit(v)}" for k, v in props.items())
        stmts.append(
            f"MATCH (a:Entity {{name: {q(s)}}}), (b:Entity {{name: {q(t)}}}) "
            f"MERGE (a)-[x:`{r}`]->(b){sets}"
        )
    return stmts


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reset", action="store_true", help="delete all nodes before seeding")
    ap.add_argument("--export", metavar="FILE", help="write the Cypher script (for the WASM demo) and exit")
    args = ap.parse_args()

    if args.export:
        with open(args.export, "w", encoding="utf-8") as f:
            f.write("\n".join(s + ";" for s in cypher_script()) + "\n")
        print(f"Cypher script written to {args.export}")
        return

    store = os.getenv("KG_STORE", "./harry_potter.rl")
    with relate.connect(store) as conn:
        if args.reset:
            conn.execute("MATCH (n) DETACH DELETE n")
            print("Graph reset.")
        for stmt in cypher_script():
            conn.execute(stmt)
        conn.flush()
        nodes = conn.execute("MATCH (n:Entity) RETURN count(n) AS c").single()["c"]
        rels = conn.execute("MATCH (:Entity)-[r]->(:Entity) RETURN count(r) AS c").single()["c"]
    print(f"Done: {nodes} nodes, {rels} relationships in {store}")


if __name__ == "__main__":
    main()
