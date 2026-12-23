"""Answers to the plain commands in bmo/voice_commands.py: memory, journal, quiet mode, voice and face ID."""
import re

from bmo import alarm_phrases
from bmo.arabic_speech import arabic_result
from bmo.brain import latin_name, transliterate_name_ar
from bmo.core.shared import CFG, S
from bmo.log import PRIVATE, get_log

log = get_log("VOICEID")

# Speech-to-text writes some names wrong; without this a voice is kept under the wrong spelling.
_NAME_ALIASES = {"ahmed": "Ahmad"}


def _normalize_name(name):
    return _NAME_ALIASES.get(name.lower(), name)


class Commands:
    """The part of the agent that answers these commands itself, without the brain."""

    def _person(self, name):
        """The name someone's voice and face are kept under: "أحمد" is the same as "Ahmad"."""
        name = _normalize_name(name.capitalize())
        same = alarm_phrases.fold(transliterate_name_ar(name))
        for known in (self._owner(), *getattr(self.voiceid, "_profiles", ())):
            if known and alarm_phrases.fold(transliterate_name_ar(known)) == same:
                return known
        return latin_name(name)

    def _voice_command(self, name, about, user_text, wav, voice_name, speaker_name, arabic):
        """Answer one of bmo/voice_commands.py's commands. False: leave it to the brain."""
        amman = CFG.get("arabic_dialect", "saudi") == "amman"
        mine = self._may_hear_private(voice_name)

        def say(english, in_amman=None, in_saudi=None):
            """`english`, or its Arabic: given here, or from the result table."""
            if arabic:
                text = (in_amman if amman or in_saudi is None else in_saudi) if in_amman else \
                    arabic_result(english, CFG.get("arabic_dialect", "saudi"))
                # An English name in an Arabic sentence is read letter by letter.
                english = re.sub(r"[A-Za-z]+", lambda m: transliterate_name_ar(m.group(0)), text)
            self.enqueue(english)

        def tell(text):
            """Something the brain wrote: its Arabic still needs vowel marks."""
            self.speak_reply(text, True) if arabic else self.enqueue(text)

        if name in ("memory", "journal", "diary", "recall") and not mine:
            if name == "memory" and voice_name:
                say(f"You're {voice_name}! I know your voice.", f"إنت {voice_name}! بعرف صوتك.",
                    f"إنت {voice_name}! أعرف صوتك.")
            else:
                self._refuse_private(voice_name, arabic)
        elif name == "memory":
            self.enqueue(self.ai.memory.summary(arabic))
        elif name == "journal":
            self.enqueue(self.journal.summary(arabic))

        # Quiet mode, BMO's own day and diary
        elif name == "quiet_off":
            self.life.end_quiet()
            say("Yay! BMO is back!", "هييي! بيمو رجع!")
        elif name == "quiet_on":
            self.life.set_quiet(hours=3)
            say("Okay. BMO will be quiet for a while. Say you can talk again when you miss me.",
                "ماشي، بيمو بيسكت شوي. لما تشتاقلي احكيلي: ارجع احكي.",
                "أبشر، بيمو بيسكت شوي. إذا اشتقت لي قول لي: ارجع تكلم.")
        elif name == "my_day":
            if not mine:
                return False   # it quotes what the owner said; a guest gets a chat instead
            self._set_state(S.THINK, "Remembering my day...")
            tell(self.life.todays_story(arabic))
        elif name == "diary":
            tell(self.life.diary(days_ago=1, arabic=arabic))

        # Voice and face ID
        elif name in ("learn_voice", "learn_face", "forget_voice", "forget_face"):
            owner = self._owner()
            if not self._may_manage_ids(voice_name):
                log.info(f"Blocked enrolment change — voice={voice_name!r}", extra=PRIVATE)
                say(f"Only {owner} can teach me new voices and faces. Ask {owner} to do it!",
                    f"بس {owner} مسموحله يعلمني أصوات ووجوه جديدة. احكوا مع {owner}!",
                    f"بس {owner} مسموح له يعلمني أصوات ووجوه جديدة. كلموا {owner}!")
            elif not about:
                what, ar = ("voice", "صوتي") if name == "learn_voice" else ("face", "وجهي")
                say(f"As who? Say it with your name, like: remember my {what} as {owner or 'Ahmad'}.",
                    f"باسم مين؟ احكيها مع اسمك، زي: احفظ {ar} باسم {owner or 'أحمد'}.",
                    f"باسم مين؟ قولها مع اسمك، مثل: احفظ {ar} باسم {owner or 'أحمد'}.")
            elif name == "learn_voice":
                say(self.voiceid.enroll(self._person(about), wav))
            elif name == "learn_face":
                self._set_state(S.THINK, "Learning your face...")
                say(self.faceid.enroll(self._person(about)))
            else:
                say((self.voiceid if name == "forget_voice" else self.faceid).forget(self._person(about)))
        elif name == "voices":
            say(self.voiceid.list_known())
        elif name == "faces":
            say(self.faceid.list_known())
        elif name == "who_am_i":
            if speaker_name:
                say(f"You're {speaker_name} — I'd know that voice anywhere!",
                    f"إنت {speaker_name}! بعرف هالصوت من بين مية صوت.",
                    f"إنت {speaker_name}! أعرف هالصوت من بين مية صوت.")
            else:
                say("I don't recognize your voice yet. Say 'remember my voice as' and your name!",
                    "لسا ما بعرف صوتك. احكي: احفظ صوتي باسم، وبعدها اسمك!",
                    "للحين ما أعرف صوتك. قول: احفظ صوتي باسم، وبعدها اسمك!")

        # Forgetting, and "what did I say about X"
        elif name == "wipe":
            self._do_action({"action": "wipe_memory"}, user_text, voice_name, arabic=arabic)
        elif name == "reset":
            self.ai.reset(forget_facts=False)
            say("Conversation cleared. But I still remember who you are!",
                "نسيت هالمحادثة، بس لسا متذكرك إنت!", "نسيت هالمحادثة، بس للحين أتذكرك!")
        elif name in ("recall", "about"):
            memories = self.semantic_memory.recall(about) if mine else []
            if memories:
                tell(self.ai.summarise("\n".join(f"- {m}" for m in memories),
                                       f"شو بتتذكر عن {about}؟" if arabic else f"What do you remember about {about}?",
                                       arabic=arabic, dialect=CFG.get("arabic_dialect", "saudi")))
            elif name == "about":
                return False   # "what do you know about space?" is a general question
            else:
                say(f"I don't remember you mentioning anything about {about}.",
                    f"ما بتذكر إنك حكيتلي إشي عن {about}.", f"ما أذكر إنك قلت لي شي عن {about}.")
        else:
            return False
        return True
