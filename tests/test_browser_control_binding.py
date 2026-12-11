import unittest

from orchestration.browser_control_binding import normalize_generated_button_ids


def click_plan(identifier, caption, result="#status"):
    return [
        {"type": "expect_text_exact", "selector": f"#{identifier}", "text": caption},
        {"type": "click_expect_change", "selector": f"#{identifier}", "result_selector": result, "text": "Changed"},
    ]


class ControlBindingTests(unittest.TestCase):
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
