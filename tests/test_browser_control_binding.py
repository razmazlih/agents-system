import unittest

from orchestration.browser_control_binding import named_button_selector, normalize_generated_button_ids


def click_plan(identifier, caption, result="#status"):
    return [
        {"type": "expect_text_exact", "selector": f"#{identifier}", "text": caption},
        {"type": "click_expect_change", "selector": f"#{identifier}", "result_selector": result, "text": "Changed"},
    ]


class ControlBindingTests(unittest.TestCase):
    def test_local_control_ids_never_replace_supplied_selectors_or_guess_ambiguous_captions(self):
        from orchestration.browser_control_binding import offer_control_ids
        labels = ["חזור", "הבא"]
        expected = offer_control_ids("Create a small site", labels)
        self.assertEqual(set(expected.values()), set(labels))
        self.assertEqual(offer_control_ids("Create a small site", labels[::-1]), expected)
        for goal in ("Use #next", "Use id=next", 'Keep ID="back".'):
            self.assertEqual(offer_control_ids(goal, labels), {})
        for ambiguous in (["Next", "Previous"], ["Next", "next", "הבא"], ["א\nב"]):
            self.assertEqual(offer_control_ids("Create a site", ambiguous), {})

    def test_followup_locators_are_unique_literal_user_captions_only(self):
        from orchestration.browser_control_binding import retained_button_ids

        labels = {"השהה", "Resume", "A & B"}
        markup = ('<button id="act-6">השהה</button><button id="next">Resume</button>'
                  '<button id="blend">A &amp; B</button><button id="other">Unrequested</button>'
                  '<output id="private">Secret answer</output><script src="app.js"></script>')
        self.assertEqual(retained_button_ids(markup, labels),
                         {"#act-6": "השהה", "#next": "Resume", "#blend": "A & B"})
        self.assertEqual(retained_button_ids(markup, set()), {})
        self.assertEqual(retained_button_ids(markup, {"RESUME"}), {})
        button = '<button id="send">Resume</button>'
        for unsafe in (button + '<p id="send"></p>', button + '<button>Resume</button>',
                       button + '<button id="t">RESUME</button>', button + '<i id="SEND"></i>',
                       button.replace("send", "bad.name"), button.replace("send", "two ids"),
                       button.replace("send", "123"), button.replace("button", "span"),
                       button.replace("id=", 'aria-label="Other" id='), button.replace("id=", 'disabled id='),
                       button.replace("id=", 'onclick="x()" id='), button.replace("id=", 'id="extra" id='),
                       button + '<script>change()</script>', "<template>" + button + "</template>",
                       "<svg>" + button + "</svg>", button + "${extra}", button[:-9]):
            with self.subTest(unsafe=unsafe):
                self.assertEqual(retained_button_ids(unsafe, labels), {})

    def test_entry_fields_bind_only_named_editable_inputs_and_distinguish_live_typing(self):
        from orchestration.browser_control_binding import input_targets

        for goal, fields, live in (
            ("Enter a description in #what. While you type in #filter, show matches in #hits.",
             {"#what", "#filter"}, {"#filter"}),
            ("Two text inputs #first and #last, project initials in #preview.", {"#first", "#last"}, set()),
            ("Add an address in #address with the #save button.", {"#address"}, set()),
            ("A number input #count from 0 to 9, and a search field #q.", {"#count", "#q"}, set()),
            ("הוסף שדה קלט #price והצג את הסכום בתוך #total.", {"#price"}, set()),
            ("During submission show progress in #percent. Display the result in #amount.", set(), set()),
            ('A button called "type in #not-a-field". Do not add a text input #old.', set(), set()),
            ("Use a checkbox input #check and a disabled text field #result.", set(), set()),
            ("Fill the background in #bbaadd. Fill the border in #abc.", set(), set()),
            ("A text input #abc, with border color #fff.", {"#abc"}, set()),
            ("Put a heading in #title. Print #count in #total when #submit is pressed.", set(), set()),
        ):
            with self.subTest(goal=goal):
                self.assertEqual(input_targets(goal), (fields, live))

    def test_only_a_whole_literal_explicit_button_can_supply_a_css_selector(self):
        self.assertEqual(named_button_selector("button:text-is('Guardar')", {"Guardar"}),
                         ('button[aria-label="Guardar"]', "Guardar"))
        for raw in ("button:has-text('Guard')", "button:has-text('guardar')", "button:has-text('Guardar'),a",
                    "a:has-text('Guardar')", "#submit", "button:has-text('x]')",
                    "button:has-text('x\\\\')", "button:has-text('x\\n')", "button:has-text('x\\\"')"):
            with self.subTest(raw=raw):
                self.assertEqual(named_button_selector(raw, {"Guardar", "x]", "x\\\\", "x\\n", 'x"'}), (raw, None))

    def test_a_revision_cannot_replace_existing_selectors_with_an_inferred_control(self):
        from orchestration.engineering import _ground_button_checks

        raw = {"browser": {"actions": [["click_expect_change", "button:has-text('Join')", "#members", "1"]]}}
        self.assertEqual(_ground_button_checks(raw, 'Add a "Join" button to the same page.'), raw)

    def test_renames_only_case_variants_and_their_literal_references(self):
        original = (
            '<button data-note="say id=Save" ID = "Save">Save &amp; <b>close</b></button>\n'
            '<button id=Reset>Reset</button><label for="Save">Label</label>\n'
            "<p id='status' aria-labelledby='heading Save\tReset'>Ready</p>"
            '<script src="app.js" defer></script>'
        )
        expected = (
            '<button data-note="say id=Save" ID = "save">Save &amp; <b>close</b></button>\n'
            '<button id=reset>Reset</button><label for="save">Label</label>\n'
            "<p id='status' aria-labelledby='heading save\treset'>Ready</p>"
            '<script src="app.js" defer></script>'
        )
        actions = click_plan("save", "Save & close") + click_plan("reset", "Reset")
        self.assertEqual(normalize_generated_button_ids(original, actions, "Build a tool"), expected)

    def test_user_selectors_and_declared_ids_are_preserved(self):
        original = '<button id="Save">Save</button>'
        for mention in ('Use #Save.', 'Use the button #save.', 'Set id="save".', 'Set ID=Save.'):
            with self.subTest(mention=mention):
                self.assertEqual(normalize_generated_button_ids(original, click_plan("save", "Save"), mention), original)

    def test_ambiguous_or_dynamic_markup_is_unchanged(self):
        native = '<button id="Save">Save</button>'
        cases = [
            '<input id="Save" type="button" value="Save">',
            '<div id="Save" role="button">Save</div>',
            '<svg><button id="Save">Save</button></svg>',
            '<iframe>' + native + '</iframe>',
            '<button id="Save">Saving</button>',
            '<button id="Save" id="other">Save</button>',
            native + '<button id="save">Also save</button>',
            native + '<span id="Save">Also save</span>',
            '<template>' + native + '</template>',
            '<button id="{{ Save }}">Save</button>',
            '<button id="Save" @click="save">Save</button>',
            native + '<script>document.getElementById("Save").focus();</script>',
            native + '<style>#Save { color: red; }</style>',
            native + '<style>button[id="Save"] { color: red; }</style>',
            native + '<a href="#Save">Jump</a>',
            native + '<div aria-controls="&#83;ave">Other</div>',
        ]
        for original in cases:
            with self.subTest(original=original):
                self.assertEqual(normalize_generated_button_ids(original, click_plan("save", "Save"), ""), original)

    def test_requires_a_click_and_one_exact_caption_without_selector_conflicts(self):
        original = '<button id="Save">Save</button>'
        plan = click_plan("save", "Save")
        for actions in (
            plan[:1], plan[1:],
            plan + [{"type": "expect_text_exact", "selector": "#save", "text": "Saving"}],
            click_plan("save", "Save", "#Save"),
        ):
            with self.subTest(actions=actions):
                self.assertEqual(normalize_generated_button_ids(original, actions, ""), original)
