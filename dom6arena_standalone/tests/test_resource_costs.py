"""Synthetic paired format-641 views with shared and repeated engagements."""
from dataclasses import replace
import gzip
import json
from pathlib import Path
import struct
import tempfile
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from dom6arena import desktop_backend, resource_ledger as costs, savecrc, test_library, trn_parse, turn_archive
from test_binary_records import body, command, report, turn
from test_web_integration import local_server


def engagement(*, gem=3):
    opening = [body(0), body(1, nation=6)]
    leaders = [command(0, "N", item=1, gems=gem), command(1, "A", gems=5)]
    raw = bytearray(report(opening, leaders, *((side, 447, 0, 1) for side in range(4))))
    struct.pack_into("<I", raw, 15, 6)
    return bytes(raw)


def view(nation, *battles, gems=1):
    uid, name = (0, "N") if nation == 67 else (1, "A")
    raw = bytearray(turn([body(uid, nation=nation)], [command(uid, name, gems=gems)], b"gameO")
                    + b"".join(battles) + bytes(2))
    struct.pack_into("<I", raw, 26, nation)
    return savecrc.fix(bytes(raw))


class ResourceCosts(unittest.TestCase):
    def test_both_sides_and_full_only_means(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for n in (67, 6):
                (root / f"{n}.trn").write_bytes(view(n, engagement()))
            detail = root / "battle.gz"
            log = ("67 vs 6 in lnr 3 (castlemode 2)\ncreatevcr to67 lnr3 seed81\n"
                   "battle winner 67, afterbatticks 150000\nhostack 1")
            row = desktop_backend.read_result(root, log, 67, 6, 3, {0}, 1, detail)
            ledgers = json.loads(gzip.decompress(detail.read_bytes()))["resource_ledger"]
        values = {k: v["costs"] for k, v in ledgers.items()}
        self.assertEqual({int(k):v for k,v in values.items()}, row["resource_costs"])
        self.assertEqual(values["67"]["unresolved_items"], 1)
        self.assertEqual(values["6"]["decreased"], {"S": 4})
        base = dict(winner=6, player=67, enemy=6)
        partial = dict(values, **{"6": dict(values["6"], partial=True, net={"S": 50})})
        result = test_library.battle_summary([dict(base, resource_costs=values),
                                              dict(base, resource_costs=partial), base])["resource_costs"]
        self.assertEqual(result["player"]["complete"], 2)
        self.assertEqual(result["enemy"]["partial"], 1)
        self.assertEqual(result["enemy"]["missing"], 1)
        self.assertEqual(result["enemy"]["average"]["net"], {"S": -4})

    def test_map_endpoint_validates_source_bytes_and_combines_loaded_files(self):
        with tempfile.TemporaryDirectory() as folder, local_server(Path(folder)) as (server, url):
            server.paths["root"] = str(Path(folder) / "saves")
            server.paths["library"] = str(Path(folder) / "library")
            for n in (67, 6):
                path = Path(folder) / f"{n}.trn"
                raw = view(n, engagement())
                path.write_bytes(raw)
                server.turns[str(n)] = path, dict(nation=n, turn=39, turn_hash=turn_archive._sha(raw))
            request = Request(url + "turn-costs", data=json.dumps(dict(id="67", views=["6"])).encode(),
                              headers={"Origin":server.origin, "Content-Type":"application/json"})
            with urlopen(request, timeout=5) as response:
                data = json.load(response)
            self.assertEqual(data["joined"], {"6":1})
            self.assertFalse((Path(folder) / "library").exists())
            (Path(folder) / "67.trn").write_bytes(view(67, engagement(gem=2)))
            with self.assertRaises(HTTPError) as raised:
                urlopen(request, timeout=5)
            raised.exception.close()

    def test_linked_mount_barding_is_counted_once_for_commander_zero(self):
        mount = bytearray(body(9, master=0))
        struct.pack_into("<H", mount, 77, 812)
        raw = turn([body(0, master=-2), mount], [command(0, "N")])
        observed = costs._carriers(raw, costs.binary_records.current(raw))
        self.assertEqual(set(observed), {0})
        self.assertEqual(observed[0].items, (812,))

    def test_same_type_survivors_transfers_and_fallen_equipment(self):
        unit = costs.Carrier(67, 447, "A", (2,) + (0,)*8, (23, 23), True, 3)
        second = replace(unit, items=(), name="B")
        gone = replace(unit, name="C", items=(13,))
        before = {1:unit, 2:second, 3:gone}
        after = {1:replace(unit, province=9, gems=(0,)*9, items=(23,)),
                 2:replace(second, gems=(3,)+(0,)*8, items=(23, 13))}
        row = dict(province=3, start={67:{447:3}}, start_commanders={67:{447:3}},
                   end={67:{447:2}}, end_commanders={67:{447:2}})
        result = costs.account(67, before, after, {}, row)
        compact = costs.costs(result)
        self.assertEqual(result["members"], {"elsewhere":[1], "present":[2], "lost":[3]})
        self.assertEqual(compact["net"], {"F":-1})
        self.assertEqual(compact["decreased"], {"F":2})
        self.assertEqual(compact["gained"], {"F":1})
        self.assertEqual(compact["fallen"], {"F":2})
        self.assertEqual(compact["matched_items"], 2)
        self.assertEqual(compact["unresolved_items"], 0)
        forms = {67:{447:2, 448:1}}
        changed = costs.account(67, before, after, {}, dict(row, end=forms, end_commanders=forms))
        self.assertEqual(changed["unknown"], 1)
        self.assertEqual(changed["fallen"], {})
        # A missing survivor is a discrepancy. Do not silently charge its inventory.
        del after[1]
        result = costs.account(67, before, after, {}, row)
        self.assertEqual(result["unknown"], 2)
        self.assertEqual(result["fallen"], {})
        self.assertEqual(result["differences"][0]["found"], 1)

    def test_archive_map_and_next_battle_boundaries(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "turn.trn"
            root = Path(folder) / "library"
            def add(data):
                source.write_bytes(data)
                return turn_archive.capture(source, root=root)["id"]
            one, two = engagement(), engagement(gem=2)
            first = add(view(67, one, two))
            single = turn_archive.battle_history(root, first)
            self.assertTrue(single["reports"][0]["ledger"]["defender"]["partial"])
            second = add(view(6, one, two, gems=4))
            for kwargs in ({}, {"selected":turn_archive.resolve(root, first)}):
                result = turn_archive.battle_history(root, first, **kwargs)
                self.assertEqual(result["joined"], {6:2})
                a, b = [r["ledger"] for r in result["reports"]]
                self.assertEqual(a["attacker"]["net"], {"S":-1})
                self.assertEqual(b["attacker"]["net"], {"S":-1})
                self.assertEqual(a["defender"]["net"], {})
                self.assertEqual(b["defender"]["net"], {"S":-1})
                self.assertEqual(b["defender"]["source"], second)
            # Rehosted national records cannot silently override one another.
            add(view(6, one, two, gems=2))
            ambiguous = turn_archive.battle_history(root, first)
            self.assertEqual(ambiguous["joined"], {})
            self.assertTrue(ambiguous["warnings"])

    def test_duplicate_opening_wrong_roster_and_unreadable_later_replay(self):
        one = engagement()
        def table(n, *battles):
            raw = view(n, *battles)
            rows, _ = trn_parse.archived_battles(raw, offsets=True)
            costs.annotate(raw, rows, n)
            return rows
        target = table(67, one)
        for other in (table(6, one, one), table(6, engagement(gem=4))):
            self.assertEqual(turn_archive._merge_reports(target, other, 6, "other"), 0)
        incomplete = table(67, one, trn_parse.VCR_MAGIC)[0]["ledger"]["attacker"]
        self.assertTrue(incomplete["partial"])
        self.assertEqual(incomplete["net"], {})
