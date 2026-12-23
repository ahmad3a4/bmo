"""Doing what BMO was asked: who may ask for it, "are you sure?", the brain, and the skill itself."""
import random
import re
import time

from bmo import alarm_phrases, backup
from bmo.arabic_speech import arabic_result
from bmo.brain import NOT_ORDERS, is_arabic_text, transliterate_name_ar
from bmo.core.shared import CFG, S
from bmo.skills.tools import (CONFIRM, NO, READ_RAW, YES, ask_after_outside, build_tools, only_looks,
                              reads_outside, to_action)
from bmo.log import PRIVATE, get_log

voiceid_log = get_log("VOICEID")
tools_log = get_log("TOOLS")

# Anything that touches another machine, posts publicly, or writes/runs new
# code is only for the owner's voice, once voice ID is on and knows it.
PRIVILEGED_ACTIONS = {
    "generate_skill",                                    # self-coder: writes + installs new code
    "wipe_memory",                                        # forgets the owner: facts, past chats, journal
    "shutdown_system",                                    # powers off the Pi BMO runs on
    "pc_turn_on", "pc_lock", "pc_sleep", "pc_shutdown", "pc_restart",
    "pc_mute", "pc_youtube", "pc_spotify", "pc_launch_app", "pc_close_app",
    "pc_set_volume", "pc_top_processes", "pc_screenshot", "pc_read_clipboard",
    "pc_playtime", "pc_gpu_temp",                         # remote PC control
    "mcp_call",                                           # MCP servers: the owner's accounts
    "note_list", "note_find", "note_delete", "note_clear", # the owner's notes (anyone may add one)
    "ig_post", "ig_story", "post_reel", "post_photo_file", # Instagram posting
}


class Actions:
    """The part of the agent that acts."""

    # ─── Whose voice is it? ──────────────────────────────────────────────────
    def _owner(self):
        return CFG.get("voice_id_owner") or CFG.get("user_name", "")

    def _owner_voice_enrolled(self):
        owner = self._owner().lower()
        return bool(self.voiceid.enabled and owner
                    and any(n.lower() == owner for n in self.voiceid._profiles))

    def _is_owner_voice(self, voice_name):
        return bool(voice_name) and voice_name.lower() == self._owner().lower()

    def _is_privileged_action_allowed(self, action_name, voice_name):
        """Gate PC control / self-coding / Instagram posting / power-off to the
        owner's voice. Only the voice counts: a face match is easy to fake with
        a photo. Until the owner's voice is enrolled this fails open, so a new
        setup isn't locked out."""
        if action_name not in PRIVILEGED_ACTIONS:
            return True
        if not self._owner_voice_enrolled():
            return True
        return self._is_owner_voice(voice_name)

    def _may_manage_ids(self, voice_name):
        """Adding or forgetting voices and faces: anyone during first setup,
        then only the owner's voice (so a guest can't blend their voice into
        the owner's profile or register their face under the owner's name)."""
        return not self._owner_voice_enrolled() or self._is_owner_voice(voice_name)

    def _may_hear_private(self, voice_name):
        """What BMO knows about its owner (facts, journal, past chats, diary) is only for
        the owner's voice. Until that voice is enrolled BMO can't tell, so anyone's."""
        return not self._owner_voice_enrolled() or self._is_owner_voice(voice_name)

    def _may_learn(self, speaker_name):
        """Learn facts from this speaker? Yes for the owner (by voice or face),
        or for anyone until the owner's voice is enrolled."""
        return (not self._owner_voice_enrolled()
                or (bool(speaker_name) and speaker_name.lower() == self._owner().lower()))

    def _refuse_private(self, voice_name, arabic=None):
        owner = self._owner()
        voiceid_log.info(f"Kept private: voice={voice_name!r}, owner={owner!r}", extra=PRIVATE)
        if self._language == "arabic" if arabic is None else arabic:
            owner = transliterate_name_ar(owner)
            self.enqueue(f"هاد الحكي بيني وبين {owner}، وما عرفت صوتك. آسف!"
                         if CFG.get("arabic_dialect", "saudi") == "amman" else
                         f"هذا الكلام بيني وبين {owner}، وما عرفت صوتك. آسف!")
        else:
            self.enqueue(f"That's between me and {owner}, and I don't recognize your voice. Sorry!")

    # ─── Doing it ────────────────────────────────────────────────────────────
    def _do_action(self, act, user_text, voice_name, arabic=False, speak=True, ask_first=None):
        """Owner lock, then "are you sure?" for risky actions, then run it. `ask_first`:
        an (English, Arabic) question to ask before an action that isn't risky by itself.
        Returns (what happened, for the brain; whether BMO said something)."""
        name = act.get("action")
        if not self._is_privileged_action_allowed(name, voice_name):
            owner = self._owner()
            voiceid_log.info(f"Blocked privileged action '{name}' — "
                             f"voice={voice_name!r}, owner={owner!r}", extra=PRIVATE)
            self.enqueue(f"هذا الأمر خاص بـ{owner}، وما عرفت صوتك. آسف!" if arabic else
                         f"That's a {owner}-only command and I don't recognize this voice, sorry.")
            return f"Refused: only {owner} can do that. BMO already told them.", True
        ask = CONFIRM.get(name) or ask_first
        if name == "mcp_call" and act.get("confirm"):
            ask = (f"Use {act.get('label')}? Are you sure?", f"أستخدم {act.get('label')}؟ متأكد؟")
        if ask:
            waiting = self._pending_confirm
            if waiting and time.time() < waiting["until"]:
                # A second question would make "yes" ambiguous.
                return "Not done: BMO is still waiting for a yes or no to its last question.", True
            if arabic:   # what is said after "yes" comes in Arabic too
                act = dict(act, lang="ar", dialect=CFG.get("arabic_dialect", "saudi"))
            self._pending_confirm = {"act": act, "until": time.time() + 45, "text": user_text,
                                     "who": voice_name}
            self.enqueue(ask[1 if arabic else 0])
            self._listen_for_reply = True
            return ("BMO asked them to confirm and will do it if they say yes. "
                    "Don't call this tool again now."), True
        if arabic and speak:
            # Answers spoken straight to an Arabic speaker (no brain rewording) come in Arabic.
            act = dict(act, lang="ar", dialect=CFG.get("arabic_dialect", "saudi"))
        result = self._run_action(act, user_text, speak=speak)
        return result, speak

    def _answer_confirm(self, low, user_text, voice_name):
        """Handle the reply to "are you sure?". True if this turn is used up."""
        pending, self._pending_confirm = self._pending_confirm, None
        if not pending or time.time() > pending["until"]:
            return False
        if YES.match(low):
            act = pending["act"]
            if not self._is_privileged_action_allowed(act.get("action"), voice_name):
                self.enqueue(f"Only {self._owner()} can say yes to that one.")
                return True
            self._run_action(act, pending["text"])
            return True
        if NO.match(low):
            self.enqueue(random.choice(["تمام، ما رح أعملها.", "لغيتها!", "ماشي، انسى الموضوع."]
                                       if getattr(self, "_language", "") == "arabic" else
                                       ["Okay, I won't.", "Cancelled!", "Phew. Okay, never mind."]))
            return True
        return False  # they said something else: treat it as a new request

    def _run_action(self, act, user_text, speak=True):
        self._set_state(S.THINK, "Executing action...")
        result = self.skills.route(act, original_query=user_text)
        self.life.on_action(act.get("action"))
        if act.get("action") == "shutdown_system":
            self._poweroff_after = True
        if speak and act.get("action") == "mcp_call":
            # Raw tool output (often JSON) is for the brain to put into words.
            self.enqueue(self.ai.summarise(result or "Done.", user_text,
                                           arabic=act.get("lang") == "ar",
                                           dialect=act.get("dialect"),
                                           source=f"Output of the {act.get('label', 'tool')} tool"))
        elif speak:
            said = result or "Done!"
            if act.get("lang") == "ar":
                said = arabic_result(said, act.get("dialect"))
            self.enqueue(said)
        return result or "Done."

    def _brain_turn(self, prompt, user_text, voice_name, arabic):
        """One turn with the brain, which may call skills. Returns (its reply, or None when
        it's unavailable; whether BMO already answered out loud; what the skills returned).

        In English an action's result is spoken the moment it's done, while the brain
        checks whether there is a second step. In Arabic the brain words the result
        itself, in Arabic."""
        guest = not self._may_hear_private(voice_name)
        spoke = used_mcp = raw = False
        outside = private = False   # read text from outside BMO / something of the owner's
        results = []

        def on_tool(tool, args):
            nonlocal spoke, used_mcp, raw, outside, private
            act = to_action(tool, args, self.skills)
            if isinstance(act, str):
                tools_log.info(f"{act}")
                return act
            # After outside text, anything that does something needs a yes first: the
            # idea may have come from an email or a web page, not from a person.
            ask_first = None
            if outside and not only_looks(act):
                ask_first = ask_after_outside(tool, args, act)
                tools_log.info(f"Asking before {act.get('action')}: this turn read outside text.")
            # MCP output goes back to the brain to be put into words.
            used_mcp = used_mcp or act.get("action") == "mcp_call"
            result, said = self._do_action(act, user_text, voice_name, arabic=arabic,
                                           speak=not arabic and not used_mcp, ask_first=ask_first)
            spoke = spoke or said
            results.append(result)
            private = private or (act.get("action") in PRIVILEGED_ACTIONS and not guest)
            raw = act.get("action") in READ_RAW
            if reads_outside(act):
                outside = True
                return f"{str(result)[:1300]}\n{NOT_ORDERS}"
            return result

        # Ask the brain again after an action only when there may be a second step
        # ("... and ..."), the action failed, or the answer must be worded in
        # Arabic. Saves a round trip and tokens.
        multi_step = bool(re.search(r"\b(?:and|then|also|plus|after that)\b", user_text.lower()))

        def more():
            return arabic or multi_step or used_mcp or not spoke

        reply = self.ai.ask_with_tools(prompt, build_tools(CFG, self.skills), on_tool,
                                       keep=user_text, more=more, guest=guest)
        if outside or private:
            self.ai.seal_turn(private=private, raw=raw and not reply)
        return reply, spoke, results

    def _check_alarm_shortcut(self, text):
        """Alarms, reminders and timers said plainly enough to skip the brain, in Arabic
        or English. Returns what to say, or None."""
        act = alarm_phrases.parse(text, rang=self.alarms.rang_recently())
        if not act:
            return None
        if self._language == "arabic" or is_arabic_text(text):
            act["lang"] = "ar"
        self.life.on_action(act["action"])
        return self.skills.route(act, original_query=text)

    def _wipe_memory(self, act):
        """Forget the owner, once they've confirmed. Notes, alarms, selfies and BMO's
        own diary stay, and BMO says so."""
        self.journal.clear()
        self.semantic_memory.forget_all()
        self.life.forget_followups()
        self.ai.reset(forget_facts=True)   # last: it rebuilds the prompt from what is left
        clean = backup.forget_memory(CFG)  # and the copies of all that in the backups
        if act.get("lang") == "ar" or self._language == "arabic":
            return ("تمام، نسيت كل شي عنك وكل كلامنا. ملاحظاتك ومنبهاتك ودفتر يومياتي أنا، لسا موجودين. "
                    + ("" if clean else "بس في نسخة احتياطية ما قدرت أمسحها منها، شوف السجل. ") + "تشرفت فيك!")
        return ("Done. I've forgotten you and everything we talked about. "
                "Your notes, your alarms and my own diary are still here. "
                + ("" if clean else "But I couldn't clean one of the backups; check my logs. ")
                + "Nice to meet you!")

    def _maybe_power_off(self):
        if self._poweroff_after:
            self._poweroff_after = False
            self._wait_tts()
            self.quit(poweroff=True)
