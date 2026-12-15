"""Smoke tests for Components V2 layouts and record presentation."""

import unittest

import bot


def record(**overrides):
    item = {
        "id": 1,
        "guild": 123,
        "submitter": 456,
        "category": "Raids",
        "activity": "The Fractured Archive",
        "variant": "Trio",
        "members": "Vecs, Mohi, Hokage",
        "member_ids": "456,789,100",
        "ms": 872600,
        "pb_date": "2026-11-07",
        "proof": "https://example.com/proof.png",
        "status": "pending",
        "updated": "2026-11-07T22:00:00+00:00",
    }
    item.update(overrides)
    return item


class PBLayoutTests(unittest.TestCase):
    def test_tfa_six_man_is_submittable_and_fits_full_leaderboard(self):
        activity = "The Fractured Archive"
        variants = bot.RAIDS[activity]
        self.assertEqual(variants, ["Solo", "Duo", "Trio", "4-Man", "5-Man", "6-Man"])
        options = bot.all_raid_submission_options()
        self.assertIn("The Fractured Archive|||6-Man", [option.value for option in options])
        self.assertLessEqual(len(options), 25)
        self.assertEqual(bot.team_size("Raids", "6-Man", activity), 6)

        # Exercise the Discord component budget with a record in every bracket.
        board = bot.RaidLeaderboard(activity, [
            (variant, [record(id=index, activity=activity, variant=variant)])
            for index, variant in enumerate(variants, 1)
        ])
        self.assertEqual(len(board.children), 7)
        self.assertLessEqual(board.total_children_count, 40)
        headings = [line for item in board.walk_children()
                    if isinstance(item, bot.ui.TextDisplay)
                    for line in item.content.splitlines() if line.startswith("### ")]
        self.assertEqual(headings, [f"### {variant}" for variant in variants])

    def test_raid_order_and_tfa_name(self):
        self.assertEqual(
            list(bot.RAIDS),
            [
                "The Fractured Archive",
                "Theatre of Blood",
                "Chambers of Xeric",
                "Tombs of Amascut",
            ],
        )

    def test_public_board_and_rules_render(self):
        self.assertTrue(bot.Home())
        self.assertTrue(bot.RulesModal())
        self.assertTrue(bot.AllRaidSubmitModal())
        self.assertTrue(bot.BossSubmitModal())

    def test_active_submission_options(self):
        raid_options = bot.all_raid_submission_options()
        self.assertLessEqual(len(raid_options), 25)
        self.assertIn("The Fractured Archive|||6-Man", [o.value for o in raid_options])
        self.assertIn("Theatre of Blood|||Hard Mode · Trio", [o.value for o in raid_options])
        self.assertIn("Tombs of Amascut|||Expert · 8-Man", [o.value for o in raid_options])
        standard_bosses = [option.value for option in bot.standard_boss_submission_options()]
        special_bosses = [option.value for option in bot.special_boss_submission_options()]
        self.assertIn("Inferno", standard_bosses)
        self.assertIn("Gauntlet", standard_bosses)
        self.assertIn("Corrupted Gauntlet", standard_bosses)
        self.assertIn("Vardorvis|||Normal", special_bosses)
        self.assertIn("Vardorvis|||Awakened", special_bosses)
        self.assertTrue(bot.AllRaidSubmitModal().proof_upload.required)
        self.assertTrue(bot.BossSubmitModal().proof_upload.required)

    def test_pb_time_then_date_format(self):
        self.assertEqual(
            bot.parse_submission_details("14:32.60 | 11-08-2026"),
            ("11-08-2026", "14:32.60"),
        )

    def test_time_only_submission_uses_date_from_proof(self):
        self.assertEqual(bot.parse_submission_details("30.60"), (None, "30.60"))
        self.assertEqual(bot.parse_submission_details("14:32.60"), (None, "14:32.60"))
        modal = bot.AllRaidSubmitModal()
        self.assertFalse(modal.details_input.placeholder)
        self.assertEqual(bot.parse_pb_date("11/21/2026"), bot.datetime(2026, 11, 21).date())
        self.assertIsNone(bot.parse_pb_date(""))
        self.assertTrue(bot.ApprovePBDateModal(123))


    def test_subminute_pb_times(self):
        self.assertEqual(bot.parse_ms("30.60"), 30600)
        self.assertEqual(bot.parse_ms("00:30.60"), 30600)
        self.assertEqual(bot.parse_ms("0:30.60"), 30600)
        self.assertEqual(bot.parse_ms("14:32.60"), 872600)
        self.assertEqual(bot.parse_ms("1:02:03.50"), 3723500)
        self.assertEqual(bot.fmt(bot.parse_ms("30.60")), "30.60")
        self.assertEqual(bot.fmt(5000), "05.00")
        self.assertEqual(bot.fmt(59990), "59.99")
        self.assertEqual(bot.fmt(60000), "1:00.00")
        self.assertEqual(bot.fmt(3723500), "1:02:03.50")
        for value in ("60.00", "00:60.00", "-5.00", "0.00"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                bot.parse_ms(value)

    def test_both_pb_date_separators(self):
        for date_value in ("11/08/2026", "11-08-2026"):
            with self.subTest(date_value=date_value):
                self.assertEqual(
                    bot.parse_submission_details(f"30.60 | {date_value}"),
                    (date_value, "30.60"),
                )
                parsed = None
                for date_format in ("%m-%d-%Y", "%Y-%m-%d", "%m/%d/%Y"):
                    try:
                        parsed = bot.datetime.strptime(date_value, date_format).date()
                        break
                    except ValueError:
                        pass
                self.assertEqual(parsed.isoformat(), "2026-11-08")

    def test_pb_rules_require_membership_without_fixed_cutoff(self):
        self.assertIn("during your Novus membership", bot.PB_RULES_TEXT)
        self.assertNotIn("November 7", bot.PB_RULES_TEXT)
        self.assertEqual(bot.parse_pb_date("11/06/2026").isoformat(), "2026-11-06")
        self.assertIn("1st: 5 pts\n2nd: 3 pts\n3rd: 1 pt", bot.PB_RULES_TEXT)

    def test_paired_bosses_stay_adjacent_in_submission_order(self):
        bosses = list(bot.BOSSES)
        self.assertLess(bosses.index("Gauntlet"), bosses.index("Corrupted Gauntlet"))
        self.assertEqual(bosses.index("Corrupted Gauntlet"), bosses.index("Gauntlet") + 1)
        self.assertLess(bosses.index("Doom of Mokhaiotl"), bosses.index("Demonic Brutus"))
        self.assertEqual(bosses.index("Demonic Brutus"), bosses.index("Doom of Mokhaiotl") + 1)


    def test_raid_and_boss_navigation_render(self):
        self.assertTrue(bot.RaidBrowser(123, 0, 0, []))
        self.assertTrue(bot.Browser(123, "Bosses", 0, [("Normal", [])]))

    def test_public_boards_feature_champion_and_keep_empty_slots(self):
        champion = record(id=41, category="Bosses", activity="Vorkath",
                          variant="Standard")
        runner_up = record(id=42, category="Bosses", activity="Vorkath",
                           variant="Standard", ms=925000)
        board = bot.BossLeaderboard(
            "Vorkath", [("Standard", [champion, runner_up])]
        )
        self.assertEqual(len(board.children), 1)
        panel = board.children[0]
        self.assertTrue(any(isinstance(child, bot.ui.Section)
                            and child.accessory.label == "NOVUS #1"
                            for child in panel.children))
        text = "\\n".join(
            child.content for child in panel.children
            if isinstance(child, bot.ui.TextDisplay)
        )
        self.assertNotIn("TOP 5", text)
        self.assertIn("15:25.00", text)
        self.assertIn("Empty", text)

    def test_boss_heading_and_records_share_one_container(self):
        champion = record(id=50, category="Bosses", activity="Vorkath",
                          variant="Standard")
        board = bot.BossLeaderboard("Vorkath", [("Standard", [champion])])
        self.assertEqual(len(board.children), 1)
        panel = board.children[0]
        heading = panel.children[0]
        self.assertIsInstance(heading, bot.ui.TextDisplay)
        self.assertIn("Vorkath", heading.content)
        self.assertTrue(any(isinstance(item, bot.ui.Section)
                            and item.accessory.label == "NOVUS #1"
                            for item in panel.children))
        self.assertLessEqual(len(panel.children), 10)

    def test_two_variant_boss_stays_within_discord_component_limit(self):
        first = record(id=51, category="Bosses", activity="Vardorvis",
                       variant="Normal")
        second = record(id=52, category="Bosses", activity="Vardorvis",
                        variant="Awakened")
        board = bot.BossLeaderboard(
            "Vardorvis", [("Normal", [first]), ("Awakened", [second])]
        )
        self.assertEqual(len(board.children), 1)
        self.assertLessEqual(len(board.children[0].children), 10)
        headings = [item.content for item in board.children[0].children
                    if isinstance(item, bot.ui.TextDisplay)]
        self.assertTrue(any("Normal" in item for item in headings))
        self.assertTrue(any("Awakened" in item for item in headings))

    def test_first_place_always_uses_trophy(self):
        self.assertEqual(bot.podium_icon(1, 123), "#1")
        self.assertNotIn("🥇", bot.short_record(record(), 0))
        self.assertIn("#1", bot.short_record(record(), 0))
        board = bot.BossLeaderboard(
            "Vorkath", [("Standard", [record(id=53)])]
        )
        champion = next(child for child in board.children[0].children
                        if isinstance(child, bot.ui.Section))
        self.assertTrue(any(line.startswith("## #1 ") for line in champion.children[0].content.splitlines()))
        self.assertEqual(champion.accessory.label, "NOVUS #1")
        self.assertTrue(champion.accessory.disabled)
        self.assertEqual(champion.accessory.style, bot.discord.ButtonStyle.success)

    def test_raid_variants_have_separate_containers(self):
        modes = bot.RAIDS["Theatre of Blood"]
        board = bot.RaidLeaderboard(
            "Theatre of Blood", [(variant, []) for variant in modes]
        )
        self.assertEqual(len(board.children), 1 + len(modes))
        for variant_panel in board.children[1:]:
            self.assertLessEqual(len(variant_panel.children), 10)

    def test_all_raid_brackets_keep_green_badges_within_component_limit(self):
        for activity, variants in bot.RAIDS.items():
            for occupied in range(len(variants) + 1):
                with self.subTest(activity=activity, occupied=occupied):
                    blocks = [
                        (variant, [record(id=j+1, activity=activity, variant=variant)]
                         if j < occupied else [])
                        for j, variant in enumerate(variants)
                    ]
                    board = bot.RaidLeaderboard(activity, blocks)
                    self.assertLessEqual(board.total_children_count, 40)
                    text = "\n".join(item.content for item in board.walk_children()
                                     if isinstance(item, bot.ui.TextDisplay))
                    for variant in variants:
                        self.assertIn(f"### {variant}", text)
                    sections = [
                        item for item in board.walk_children()
                        if isinstance(item, bot.ui.Section)
                        and item.accessory.label == "NOVUS #1"
                    ]
                    self.assertEqual(len(sections), occupied)
                    for section in sections:
                        self.assertEqual(section.accessory.style, bot.discord.ButtonStyle.success)
                        self.assertTrue(section.accessory.disabled)

    def test_browsers_feature_first_record_with_native_section(self):
        first = record(id=71, category="Bosses", activity="Vorkath",
                       variant="Standard")
        boss = bot.Browser(123, "Bosses",
                           list(bot.BOSSES).index("Vorkath"),
                           [("Standard", [first])])
        raid = bot.RaidBrowser(123, 0, 0, [record(id=72)])
        for view in (boss, raid):
            self.assertTrue(
                any(isinstance(child, bot.ui.Section)
                    and child.accessory.label == "NOVUS #1"
                    for panel in view.children
                    for child in getattr(panel, "children", []))
            )


    def test_empty_board_prompt_and_no_claimed_counter(self):
        board = bot.BossLeaderboard("Vorkath", [("Standard", [])])
        text = "\n".join(
            part.content for part in board.children[0].children
            if isinstance(part, bot.ui.TextDisplay)
        )
        self.assertIn("Be the first to claim this record!", text)
        self.assertNotIn("Records Claimed", text)

    def test_champion_trophy_date_and_green_label(self):
        board = bot.BossLeaderboard(
            "Vorkath", [("Standard", [record(pb_date="2026-11-08")])]
        )
        components = board.children[0].children
        section = next(x for x in components if isinstance(x, bot.ui.Section))
        self.assertTrue(any(line.startswith("## #1 ") for line in section.children[0].content.splitlines()))
        self.assertIn(f"-# {bot.check()} November 8, 2026", section.children[0].content)
        snapshot = bot.SnapshotPanel(
            {"Chambers of Xeric": [record(pb_date="2026-11-08")]},
            [record(pb_date="2026-11-08")],
        )
        snapshot_text = "\n".join(item.content for item in snapshot.walk_children()
                                 if isinstance(item, bot.ui.TextDisplay))
        self.assertEqual(snapshot_text.count(f"-# {bot.check()} November 8, 2026"), 1)
        self.assertEqual(section.accessory.label, "NOVUS #1")
        self.assertTrue(section.accessory.disabled)
        self.assertEqual(section.accessory.style, bot.discord.ButtonStyle.success)

    def test_snapshot_uses_level_three_heading_for_each_raid_name(self):
        snapshot = bot.SnapshotPanel({"Chambers of Xeric": [record()]})
        text = "\n".join(item.content for item in snapshot.children[0].walk_children()
                         if isinstance(item, bot.ui.TextDisplay))
        for raid in bot.RAIDS:
            with self.subTest(raid=raid):
                self.assertIn(f"### {bot.activity_icon(raid)}{raid}", text.splitlines())
        self.assertIn("-# Be the first to claim this record!", text)

    def test_snapshot_lists_one_winner_per_scale_with_team_and_proof(self):
        activity = "The Fractured Archive"
        fastest = record(id=10, ms=60000, variant="5-Man", member_ids="1,2,3,4,5")
        large_tie = record(id=11, ms=70000, variant="4-Man", member_ids="6,7,8,9")
        small_tie = record(id=12, ms=70000, variant="Duo", member_ids="10,11")
        slower = record(id=13, ms=80000, variant="Solo", member_ids="12")
        same_scale_runner_up = record(id=14, ms=61000, variant="5-Man", member_ids="14,15,16,17,18")
        top = bot.snapshot_top_results([slower, large_tie, small_tie, fastest, same_scale_runner_up])
        self.assertEqual([row["id"] for row in top], [10, 12, 11])
        view = bot.SnapshotPanel({activity: top + [slower]})
        lines = [line for item in view.children[0].walk_children()
                 if isinstance(item, bot.ui.TextDisplay)
                 for line in item.content.splitlines()]
        ranked = [line for line in lines if " · [Proof](" in line]
        self.assertEqual(ranked, [
            "#1 **1:00.00** · 5-Man · [Proof](https://example.com/proof.png)",
            "#1 **1:10.00** · Duo · [Proof](https://example.com/proof.png)",
            "#1 **1:10.00** · 4-Man · [Proof](https://example.com/proof.png)",
        ])
        expected_teams = [
            "-# <@1> · <@2> · <@3> · <@4> · <@5>",
            "-# <@10> · <@11>",
            "-# <@6> · <@7> · <@8> · <@9>",
        ]
        self.assertEqual([lines[lines.index(row) + 1] for row in ranked], expected_teams)
        self.assertFalse(any(isinstance(item, bot.ui.Button) for item in view.walk_children()))
        self.assertFalse(any(bot.check() in line or "✔️" in line for line in lines))

    def test_recent_pb_titles_only_show_special_raid_variants_and_dt2_modes(self):
        cases = (
            ("Grotesque Guardians", "Standard", "Grotesque Guardians"),
            ("Vorkath", "Standard", "Vorkath"),
            ("The Fractured Archive", "Trio", "TFA"),
            ("Vardorvis", "Normal", "Vardorvis · Normal"),
            ("The Whisperer", "Awakened", "The Whisperer · Awakened"),
            ("Chambers of Xeric", "Challenge Mode · Trio", "CoX · Challenge Mode · Trio"),
            ("Theatre of Blood", "Hard Mode · 5-Man", "ToB · Hard Mode · 5-Man"),
            ("The Fractured Archive", "6-Man", "TFA · 6-Man"),
            ("Tombs of Amascut", "Expert · Solo", "ToA · Expert · Solo"),
            ("Tombs of Amascut", "Expert · Duo", "ToA · Expert · Duo"),
        )
        for activity, variant, expected in cases:
            with self.subTest(activity=activity, variant=variant):
                view = bot.SnapshotPanel(recent=[record(activity=activity, variant=variant)])
                lines = [line for item in view.children[-1].walk_children()
                         if isinstance(item, bot.ui.TextDisplay)
                         for line in item.content.splitlines()]
                self.assertIn(f"**{expected}**", lines)
                self.assertTrue(any("[Proof](" in line for line in lines))

    def test_public_proof_links_prefer_first_place_and_keep_shorter_links_that_fit(self):
        activity = "The Fractured Archive"
        champion = record(id=11, ms=872600, proof="https://example.com/" + "a" * 2350)
        small = record(id=12, ms=873600, proof="https://example.com/short")
        overflow = record(id=13, ms=874600, proof="https://example.com/" + "b" * 1800)
        snapshot = bot.fit_snapshot_panel({activity: [champion, small, overflow]}, [])
        raid = bot.linked_board_view(bot.RaidLeaderboard, activity,
                                    [("Trio", [champion, small, overflow])])
        for view in (snapshot, raid):
            with self.subTest(view=type(view).__name__):
                self.assertLessEqual(bot.pb_view_text_units(view), bot.PB_PUBLIC_TEXT_LIMIT)
                text = "\n".join(item.content for item in view.walk_children()
                                 if isinstance(item, bot.ui.TextDisplay))
                self.assertIn(f"[Proof]({champion['proof']})", text)
                self.assertIn(f"[Proof]({small['proof']})", text)
                self.assertIn(" · PB #13", text)
                self.assertNotIn(overflow["proof"], text)
                self.assertNotIn(" · PB #12", text)

    def test_budget_keeps_more_links_of_equal_priority_and_counts_repeated_pbs(self):
        first = "The Fractured Archive"
        second = "Theatre of Blood"
        third = "Chambers of Xeric"
        long_one = record(id=21, proof="https://example.com/" + "a" * 3000)
        medium_one = record(id=22, proof="https://example.com/" + "b" * 900)
        next_one = record(id=23, proof="https://example.com/" + "c" * 900)
        snapshot = bot.fit_snapshot_panel(
            {first: [long_one], second: [medium_one], third: [next_one]}, [medium_one]
        )
        text = "\n".join(item.content for item in snapshot.walk_children()
                         if isinstance(item, bot.ui.TextDisplay))
        self.assertLessEqual(bot.pb_view_text_units(snapshot), bot.PB_PUBLIC_TEXT_LIMIT)
        self.assertEqual(text.count(f"[Proof]({medium_one['proof']})"), 2)
        self.assertIn(f"[Proof]({next_one['proof']})", text)
        self.assertIn(" · PB #21", text)

    def test_board_titles_keep_variant_without_redundant_top_five(self):
        record_one = record()
        boards = [
            bot.BossLeaderboard("Vorkath", [("Standard", [record_one])]),
            bot.BossLeaderboard("Vardorvis", [("Normal", []), ("Awakened", [])]),
            bot.RaidLeaderboard("Theatre of Blood", [("Trio", [])]),
            bot.RaidBrowser(123, 0, 0, [record_one]),
            bot.Browser(123, "Bosses", 0, [("Standard", [record_one])]),
        ]
        def text_displays(root):
            for item in getattr(root, "children", []):
                if isinstance(item, bot.ui.TextDisplay):
                    yield item.content
                yield from text_displays(item)
        for board in boards:
            with self.subTest(board=type(board).__name__):
                self.assertNotIn("TOP 5", "\n".join(text_displays(board)))
        multi = "\n".join(text_displays(boards[1]))
        self.assertIn("Normal", multi)
        self.assertIn("Awakened", multi)
        self.assertIn("### Trio", "\n".join(text_displays(boards[2])))

    def test_activity_browsers_use_blue_and_primary_boards_keep_champagne(self):
        views=(bot.RaidBrowser(123,0,0,[]),bot.Browser(123,"Bosses",list(bot.BOSSES).index("Vorkath"),[("Standard",[])]))
        for view in views:
            self.assertTrue(all(int(item.accent_colour)==bot.BLUE for item in view.children
                                if isinstance(item,bot.ui.Container)))
        self.assertEqual(int(bot.Home().children[0].accent_colour),bot.TOP10_ACCENT)

    def test_gold_announcement_card_and_date(self):
        pb = record(id=81, pb_date="2026-11-08", ms=872600)
        previous = record(id=82, ms=885000)
        card = bot.FirstPlaceAnnouncementCard(
            pb, previous, "https://discord.com/channels/1/2/3"
        )
        self.assertEqual(len(card.children), 1)
        panel = card.children[0]
        self.assertEqual(int(panel.accent_colour), bot.GOLD)
        self.assertLessEqual(len(panel.children), 10)
        header = panel.children[0]
        self.assertIsInstance(header, bot.ui.Section)
        self.assertEqual(header.accessory.label, "New #1")
        self.assertEqual(header.accessory.style, bot.discord.ButtonStyle.success)
        self.assertTrue(header.accessory.disabled)
        text = "\\n".join(
            child.content for child in panel.children
            if isinstance(child, bot.ui.TextDisplay)
        ) + header.children[0].content
        self.assertIn("NEW NOVUS #1", text)
        self.assertIn("The Fractured Archive", text)
        self.assertIn("Achieved by <@456>", text)
        self.assertIn("2026-11-08", text)
        times = [child.content for child in panel.children
                 if isinstance(child, bot.ui.TextDisplay) and child.content.startswith("-# PB TIME")]
        self.assertEqual(times, ["-# PB TIME\n## 14:32.60\n-# PB DATE\n**2026-11-08**"])
        self.assertIn("12.40", text)
        self.assertIn("14:32.60", text)
        self.assertFalse(any(isinstance(child, bot.ui.MediaGallery)
                             for child in panel.children))
        self.assertFalse(any(isinstance(child, bot.ui.TextDisplay)
                             and ("Open submitted evidence" in child.content
                                  or pb["proof"] in child.content)
                             for child in panel.children))
        buttons = next(child for child in panel.children
                       if isinstance(child, bot.ui.ActionRow))
        self.assertEqual([button.label for button in buttons.children],
                         ["View Proof", "View Leaderboard"])

    def test_announcement_title_hides_non_dt2_default_but_keeps_special_variants(self):
        cases = [
            ("Alchemical Hydra", "Standard", "Alchemical Hydra"),
            ("Royal Titans", "Standard", "Royal Titans"),
            ("Vardorvis", "Normal", "Vardorvis · Normal"),
            ("The Whisperer", "Awakened", "The Whisperer · Awakened"),
            ("Theatre of Blood", "Hard Mode · Trio", "Theatre of Blood · Hard Mode · Trio"),
            ("The Fractured Archive", "Duo", "The Fractured Archive · Duo"),
        ]
        for activity, variant, expected in cases:
            with self.subTest(activity=activity, variant=variant):
                pb = record(activity=activity, variant=variant)
                header = bot.FirstPlaceAnnouncementCard(pb).children[0].children[0].children[0].content
                self.assertIn(f"## {expected}", header.splitlines())

    def test_old_first_announcement_restyle_changes_only_default_title_and_time(self):
        before = (
            "## #1 NEW NOVUS #1\n**Alchemical Hydra · Standard**\n"
            "-# Achieved by <@456>\n-# PB TIME\n## 0:59.90\n"
            "-# PB DATE\n**2026-11-17**\n[View Proof](https://example.com/proof)"
        )
        expected = before.replace("**Alchemical Hydra · Standard**", "## Alchemical Hydra").replace(
            "-# PB TIME\n## 0:59.90\n", "-# PB TIME\n## 59.90\n"
        )
        self.assertEqual(bot.restyle_first_announcement_text(before), expected)
        self.assertEqual(bot.restyle_first_announcement_text(expected), expected)
        special = "**Vardorvis · Normal**\n**Theatre of Blood · Hard Mode · Trio**"
        self.assertEqual(bot.restyle_first_announcement_text(special),
                         "## Vardorvis · Normal\n## Theatre of Blood · Hard Mode · Trio")

    def test_new_first_card_handles_non_image_evidence(self):
        pb = record(id=83, proof="https://example.com/watch")
        panel = bot.FirstPlaceAnnouncementCard(pb).children[0]
        self.assertFalse(any(isinstance(child, bot.ui.MediaGallery)
                             for child in panel.children))
        self.assertFalse(any(isinstance(child, bot.ui.TextDisplay)
                             and ("Open submitted evidence" in child.content
                                  or pb["proof"] in child.content)
                             for child in panel.children))

    def test_new_first_no_gallery_even_for_image_url(self):
        pb = record(id=84, status="approved",
                    proof="https://example.com/screenshot.png")
        view = bot.FirstPlaceAnnouncementCard(pb)
        panel = view.children[0]
        self.assertFalse(any(isinstance(child, bot.ui.MediaGallery)
                             for child in panel.children))
        links = next(item for item in panel.children
                     if isinstance(item, bot.ui.ActionRow))
        self.assertEqual(len(links.children), 1)
        self.assertEqual(links.children[0].label, "View Proof")
        self.assertEqual(links.children[0].url, pb["proof"])

    def test_image_proof_is_link_button_only_no_markdown_embed(self):
        pb = record(id=85, proof="https://cdn.discordapp.com/attachments/image.png")
        card = bot.FirstPlaceAnnouncementCard(pb, None)
        panel = card.children[0]
        texts = [x.content for x in panel.children
                 if isinstance(x, bot.ui.TextDisplay)]
        self.assertNotIn(pb["proof"], "\\n".join(texts))
        self.assertFalse(any(isinstance(x, bot.ui.MediaGallery)
                             for x in panel.children))
        linkrow = next(x for x in panel.children
                       if isinstance(x, bot.ui.ActionRow))
        self.assertEqual(linkrow.children[0].url, pb["proof"])

    def test_only_two_known_announcements_are_eligible_for_in_place_cleanup(self):
        from types import SimpleNamespace
        pb = record(id=34, status="approved",
                    activity="Vorkath",variant="Standard",ms=101400)
        body = bot.FirstPlaceAnnouncementCard(pb).children[0]
        # Mirror Discord's nested Components V2 text content.
        message = SimpleNamespace(components=[body])
        self.assertTrue(bot.matches_first_announcement(message, pb))
        self.assertFalse(bot.matches_first_announcement(
            message, dict(pb, status="pending")
        ))
        self.assertFalse(bot.matches_first_announcement(
            message, dict(pb, ms=200000)
        ))
        self.assertEqual(
            bot.EXISTING_FIRST_ANNOUNCEMENTS,
            ((1570203003233902657, 34), (1570203078253093076, 33))
        )

    def test_member_profile_uses_team_placements_and_points(self):
        p1 = record(id=101, member_ids="123,456,789", ms=600000)
        p2 = record(id=102, member_ids="123,222,333", ms=620000)
        p3 = record(id=103, member_ids="123", ms=40000,
                    category="Bosses", activity="Vorkath", variant="Standard")
        summary = bot.build_member_profile([p1, p2, p3], 123)
        self.assertEqual(summary["approved_count"], 3)
        self.assertEqual(summary["firsts"], 2)
        self.assertEqual(summary["seconds"], 1)
        self.assertEqual(summary["points"], 13)
        self.assertTrue(bot.PersonalPBProfile(123, summary))
        other = bot.build_member_profile([p1, p2, p3], 999)
        self.assertEqual(other["approved_count"], 0)
        self.assertEqual(other["points"], 0)

    def test_my_pbs_omits_recent_approval_history(self):
        record_one = record(id=201, member_ids="123", ms=40000,
                            category="Bosses", activity="Vorkath",
                            variant="Standard")
        record_two = record(id=202, member_ids="123", ms=42000,
                            category="Bosses", activity="Vorkath",
                            variant="Standard")
        profile = bot.build_member_profile([record_one, record_two], 123)
        card = bot.PersonalPBProfile(123, profile)
        content = "\\n".join(
            item.content for item in card.children[0].children
            if isinstance(item, bot.ui.TextDisplay)
        )
        self.assertIn("CURRENT TOP 5 PLACEMENTS", content)
        self.assertIn("approved PB submissions", content)
        self.assertNotIn("RECENT APPROVED PBs", content)
        self.assertNotIn("Showing the 8 most recent approvals", content)

        unranked = bot.PersonalPBProfile(999, bot.build_member_profile([record_one], 999))
        self.assertTrue(unranked)

    def test_home_has_my_pbs_button(self):
        home = bot.Home()
        actions = next(x for x in home.children[0].children
                       if isinstance(x, bot.ui.ActionRow))
        self.assertIn("My PBs", [x.label for x in actions.children])

    def test_review_card_with_media_does_not_exceed_container_limit(self):
        review = bot.Review(record())
        self.assertLessEqual(len(review.children[0].children), 10)

    def test_royal_titans_review_team_appears_in_submitted_by_header(self):
        submitted = record(
            id=35, guild=bot.NOVUS_GUILD_ID, category="Bosses", activity="Royal Titans",
            variant="Standard", member_ids="707,808", submitter=808,
            members="07 Ezra, What A Piety", ms=46800,
            pb_date="2026-11-11", status="pending",
            review_message=1570207527088431165,
        )
        previous = record(
            id=20, category="Bosses", activity="Royal Titans",
            variant="Standard", member_ids="999", ms=37200,
        )
        card = bot.Review(submitted, previous, placement=2)
        panel = card.children[0]
        header = panel.children[0].children[0].content
        self.assertIn("Submitted by <@707> · <@808>", header)
        self.assertNotIn("Listed players", header)
        def component_text(item):
            if isinstance(item, bot.ui.Section):
                return "\n".join(child.content for child in item.children
                                 if isinstance(child, bot.ui.TextDisplay))
            return getattr(item, "content", "")
        components = panel.children
        submitted_index = next(i for i,item in enumerate(components)
                               if "SUBMITTED PB" in component_text(item))
        submitted_text = component_text(components[submitted_index])
        self.assertNotIn("<@707>", submitted_text)
        self.assertNotIn("<@808>", submitted_text)
        self.assertIn("## 46.80", submitted_text)
        placement_index = next(i for i,item in enumerate(components)
                               if isinstance(item, bot.ui.Section)
                               and getattr(item.accessory,"label",None)=="NEW #2")
        current_index = next(i for i,item in enumerate(components)
                             if "CURRENT #1" in component_text(item))
        self.assertLess(submitted_index, placement_index)
        self.assertLess(placement_index, current_index)
        self.assertIn("37.20", component_text(components[current_index]))
        self.assertTrue(bot.royal_titans_35_ready_to_refresh(submitted))
        self.assertTrue(bot.royal_titans_35_ready_to_refresh(
            dict(submitted, member_ids="707")
        ))
        self.assertIn(
            "<@707> · What A Piety",
            bot.submitted_review_members(dict(submitted, member_ids="707"))
        )
        self.assertEqual(
            bot.submitted_review_members(submitted),
            "<@707> · <@808>",
        )
        self.assertTrue(bot.royal_titans_35_ready_to_refresh(
            dict(submitted, status="approved")
        ))

    def test_review_header_lists_all_members_even_when_submitter_not_in_run(self):
        # A staff reviewer should see the selected team, not only the uploader.
        item = record(
            category="Raids", activity="The Fractured Archive", variant="6-Man",
            member_ids="101,202,303,404,505,606",
            members="One, Two, Three, Four, Five, Six",
            submitter=999, ms=860000,
        )
        for status in ("pending", "approved"):
            with self.subTest(status=status):
                review = bot.Review(dict(item, status=status))
                panel = review.children[0]
                header = panel.children[0].children[0].content
                expected = " · ".join(f"<@{member}>" for member in
                                      ("101", "202", "303", "404", "505", "606"))
                self.assertIn(f"Submitted by {expected}", header)
                self.assertNotIn("<@999>", header)
                texts = [
                    "\n".join(child.content for child in section.children if isinstance(child, bot.ui.TextDisplay)) if isinstance(section, bot.ui.Section)
                    else section.content
                    for section in panel.children
                    if isinstance(section, (bot.ui.Section, bot.ui.TextDisplay))
                ]
                submitted = next(text for text in texts if "-# SUBMITTED PB" in text)
                self.assertIn(f"## {bot.fmt(item['ms'])}", submitted)
                self.assertNotIn("<@101>", submitted)
                self.assertNotIn(" · **", submitted)

    def test_staff_review_thumbnail_keeps_label_and_heading_in_same_section(self):
        from unittest.mock import patch
        pb = record(category="Bosses", activity="Royal Titans", variant="Standard", ms=46800)
        with patch.object(bot, "activity_icon", return_value="<:royal_titans:123456789> "):
            view = bot.Review(pb)
        detail = next(
            item for item in view.children[0].children
            if isinstance(item, bot.ui.Section)
            and isinstance(item.accessory, bot.ui.Thumbnail)
        )
        self.assertEqual(detail.children[0].content, "-# SUBMITTED PB")
        self.assertEqual(detail.children[1].content, "## 46.80\n-# PB DATE\n**2026-11-07**")
        self.assertEqual(detail.accessory.media.url, "https://cdn.discordapp.com/emojis/123456789.png?size=128")

    def test_review_submission_precedes_empty_current_record(self):
        pending = record(id=42, ms=46800, status="pending")
        review = bot.Review(pending, None, placement=1)
        components = review.children[0].children
        displayed = [
            item.children[0].content if isinstance(item, bot.ui.Section)
            else item.content
            for item in components
            if isinstance(item, (bot.ui.Section, bot.ui.TextDisplay))
        ]
        submitted_index = next(i for i, item in enumerate(displayed)
                               if "SUBMITTED PB" in item)
        current_index = next(i for i, item in enumerate(displayed)
                             if "CURRENT #1" in item)
        self.assertLess(submitted_index, current_index)
        self.assertIn("No approved record yet.", displayed[current_index])

    def test_review_branding_tracks_status_without_permanent_panel_star(self):
        for status,accent in (("pending",bot.BLUE),("awaiting_proof",bot.GOLD),
                              ("approved",0x57B96C),("denied",bot.RED)):
            with self.subTest(status=status):
                panel=bot.Review(record(status=status)).children[0]
                self.assertEqual(int(panel.accent_colour),accent)
                self.assertTrue(panel.children[0].children[0].content.startswith("## NOVUS | PB REVIEW\n"))

    def test_review_comparison_and_approved_card(self):
        self.assertTrue(bot.Review(record(), record(ms=1000000)))
        self.assertTrue(bot.Review(record(status="approved")))

    def test_record_formatting_and_timestamp(self):
        self.assertIn("14:32.60", bot.short_record(record(), 0))
        self.assertIn("Proof", bot.short_record(record(), 0))
        self.assertIsNotNone(bot.discord_updated("2026-11-07T22:00:00+00:00"))
        self.assertIsNone(bot.discord_updated(None))




class NewFirstAnnouncementTests(unittest.TestCase):
    def test_announcement_time_matching_accepts_old_and_short_subminute_formats(self):
        self.assertTrue(bot.announcement_time_matches("## 30.00", 30000))
        self.assertTrue(bot.announcement_time_matches("## 0:30.00", 30000))
        self.assertFalse(bot.announcement_time_matches("## 1:30.00", 30000))
        self.assertTrue(bot.announcement_time_matches("-# PB TIME\n**30.00**", 30000))
        self.assertFalse(bot.announcement_time_matches("-# PB DATE\n**30.00**", 30000))

    def test_match_only_unambiguous_legacy_announcement(self):
        from types import SimpleNamespace

        old = record(id=97, status="approved")
        message_text = bot.first_place_announcement(old, None)
        message = SimpleNamespace(components=[
            SimpleNamespace(children=[
                SimpleNamespace(content=message_text, children=[])
            ], content=None)
        ])
        self.assertIs(bot.match_legacy_first_post(message, [old]), old)
        self.assertIsNone(bot.match_legacy_first_post(message, [
            old, record(id=98, status="approved")
        ]))
        updated = SimpleNamespace(components=[
            SimpleNamespace(children=[
                SimpleNamespace(content="## 🏆 NEW NOVUS #1\\n-# PB TIME",
                                children=[])
            ], content=None)
        ])
        self.assertIsNone(bot.match_legacy_first_post(updated, [old]))

    def test_previous_approved_leader_is_from_earlier_approvals(self):
        current = record(id=103, status="approved",
                         updated="2026-11-11T20:00:00+00:00", ms=60000)
        older = record(id=101, status="approved", ms=80000,
                       updated="2026-11-11T17:00:00+00:00")
        later = record(id=102, status="approved", ms=50000,
                       updated="2026-11-11T21:00:00+00:00")
        other = record(id=104, status="approved", ms=30000,
                       activity="Vorkath",
                       updated="2026-11-11T17:00:00+00:00")
        self.assertIs(bot.previous_approved_leader(
            current, [current, older, later, other]
        ), older)
        self.assertIsNone(bot.previous_approved_leader(current, [current]))


    def test_only_a_new_fastest_approved_record_qualifies(self):
        leader = record(id=11, ms=885000)
        contender = record(id=12, ms=872600)
        tied = record(id=13, ms=885000)
        slower = record(id=14, ms=900000)
        self.assertTrue(bot.qualifies_for_first_place(contender, leader, [contender, leader]))
        self.assertTrue(bot.qualifies_for_first_place(contender, None, [contender]))
        self.assertFalse(bot.qualifies_for_first_place(tied, leader, [leader, tied]))
        self.assertFalse(bot.qualifies_for_first_place(slower, leader, [leader, slower]))
        self.assertFalse(bot.qualifies_for_first_place(contender, leader, [leader, contender]))
        self.assertFalse(bot.qualifies_for_first_place(contender, leader, []))

    def test_announcement_contains_time_players_proof_and_improvement(self):
        contender = record(id=12, ms=872600)
        leader = record(id=11, ms=885000)
        message = bot.first_place_announcement(
            contender, leader,
            "https://discord.com/channels/123/789/456"
        )
        self.assertIn("NEW NOVUS #1", message)
        self.assertIn("The Fractured Archive", message)
        self.assertIn("Trio", message)
        self.assertIn("14:32.60", message)
        self.assertIn("<@456>", message)
        self.assertIn("<@789>", message)
        self.assertIn("12.40", message)
        self.assertIn("Proof", message)
        self.assertIn("View leaderboard", message)

    def test_first_ever_record_message_is_clear(self):
        message = bot.first_place_announcement(record(), None)
        self.assertIn("First approved PB", message)
        self.assertNotIn("previous #1 by", message)

    def test_empty_leaderboard_invites_submissions_without_counter(self):
        board = bot.BossLeaderboard("Vorkath", [("Standard", [])])
        content = "\n".join(
            item.content for item in board.children[0].children
            if isinstance(item, bot.ui.TextDisplay)
        )
        self.assertIn("Be the first to claim this record!", content)
        self.assertNotIn("3/5", content)
        self.assertNotIn("Empty", content)
        raid = bot.RaidLeaderboard("The Fractured Archive", [("Solo", [])])
        self.assertTrue(any(
            "Be the first to claim this record!" in item.content
            for panel in raid.children
            for item in getattr(panel, "children", [])
            if isinstance(item, bot.ui.TextDisplay)
        ))


class PBStartupRefreshTests(unittest.TestCase):
    def test_refresh_pacing_calls_include_the_target_message(self):
        """Regression: missing message argument breaks the whole on_ready refresh."""
        import ast
        from pathlib import Path

        tree = ast.parse(Path(bot.__file__).read_text(encoding="utf-8"))
        ready = next(
            node for node in tree.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "on_ready"
        )
        calls = [
            node for node in ast.walk(ready)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in {"paced_startup_edit", "paced_top10_refresh"}
        ]
        self.assertGreaterEqual(len(calls), 4)
        self.assertEqual(sum(call.func.id == "paced_top10_refresh" for call in calls), 2)
        for call in calls:
            if call.func.id == "paced_top10_refresh":
                self.assertEqual(len(call.args), 2, "Target message and generated view required")
        for call in calls:
            self.assertTrue(call.args, "Target Discord message must be first argument")
            self.assertIsInstance(call.args[0], ast.Name)
            self.assertTrue(call.args[0].id.endswith("message"))
        boards = [node for node in ast.walk(ready) if isinstance(node, ast.Call)
                  and isinstance(node.func, ast.Name) and node.func.id == "write_linked_board"]
        self.assertEqual(len(boards), 1)
        self.assertTrue(any(kw.arg == "message" and isinstance(kw.value, ast.Name)
                            and kw.value.id == "message" for kw in boards[0].keywords))

if __name__ == "__main__":
    unittest.main()
