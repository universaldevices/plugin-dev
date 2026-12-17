
#!/usr/bin/env python3
"""
Polyglot v3 plugin for audio playback  - TTS handling
Copyright (C) 2024  Universal Devices
"""
import re
from gtts import gTTS
from udi_interface import LOGGER
import os
import pyaudio
from pydub import AudioSegment
from googletrans import Translator

#for offline text processing use pyttsx3
#py39-pyttsx3-2.90.12           Offline Text To Speech (TTS) converter for Python

class UDTTSDirective:

    def __init__(self, spoken:str):
        try:
            self.lang:str=None
            self.to_lang:str=None
            self.name:str=None
            self.spoken:str=spoken
            
        except Exception as ex:
            LOGGER.error(str(ex))

    def parse_name (self, name:str)->bool:
        try:
            pattern = r'^tts_(\w{2})_(\w{2})_(.*)$'  # Define the regular expression pattern
            match = re.match(pattern, name)  # Try to match the pattern with the name
            if not match:
                LOGGER.error("the format of the name should be tts_lang_name. eg. tts_en_hello world")
                return False

            parts = match.groups()  # Return the extracted parts as a tuple
            self.lang=parts[0]
            self.to_lang=parts[1]
            self.name=parts[2]
            return True

        except Exception as ex:
            LOGGER.error(str(ex))
            return False

class UDTTS:

    def __init__(self, path):
        self.path=path
        self.tts_directives=[UDTTSDirective]

    def parse_params(self, params, pattern=r'^tts_(.*)$'):
        self.parse_errors = []
        if params == None:
            return None
        try:
            regex = re.compile(pattern)
            self.tts_directives=[]
            for key, spoken in params.items():
                if not key or not str(key).strip():
                    if spoken and str(spoken).strip():
                        msg = f"Missing TTS key for value: '{spoken}'"
                        LOGGER.error(msg)
                        if not hasattr(self, 'parse_errors'):
                            self.parse_errors = []
                        self.parse_errors.append(msg)
                    continue
                if regex.match(key):
                    directive=UDTTSDirective(spoken)
                    if directive.parse_name(key):
                        self.tts_directives.append(directive)
            return self.tts_directives
        except Exception as ex:
            LOGGER.error(str(ex))
            return None

    def sync_orphaned_files(self):
        import glob
        if not self.path or not os.path.isdir(self.path):
            return
        active_files = {d.name + "_t.mp3" for d in self.tts_directives}
        existing_files = {os.path.basename(p) for p in glob.glob(os.path.join(self.path, "*_t.mp3"))}
        removed = sorted(existing_files - active_files)
        added = sorted(active_files - existing_files)
        if not removed:
            return
        base_dir = os.path.dirname(os.path.abspath(self.path))
        list_path = os.path.join(base_dir, "persist", "m.list")
        if len(removed) == 1 and len(added) == 1 and os.path.exists(list_path):
            old_name, new_name = removed[0], added[0]
            with open(list_path, "r") as lf:
                lines = [new_name if line.strip() == old_name else line.rstrip("\n") for line in lf]
            with open(list_path, "w") as lf:
                lf.write("\n".join(lines) + "\n")
            LOGGER.info(f"Renamed TTS entry in m.list: {old_name} -> {new_name}")
        elif os.path.exists(list_path):
            removed_set = set(removed)
            with open(list_path, "r") as lf:
                lines = ["n/a" if line.strip() in removed_set else line.rstrip("\n") for line in lf]
            with open(list_path, "w") as lf:
                lf.write("\n".join(lines) + "\n")
            LOGGER.info(f"Marked deleted TTS entries as n/a in m.list: {removed}")
        for fname in removed:
            for target in (
                os.path.join(self.path, fname),
                os.path.join(base_dir, "playlists", fname),
                os.path.join(base_dir, "tmp_sounds", "iox48." + fname),
            ):
                if os.path.lexists(target):
                    os.remove(target)
                    LOGGER.info(f"Removed orphaned TTS file: {target}")

    def generate_mp3_files(self, poly=None):
        import asyncio, inspect
        self.sync_orphaned_files()
        errors = list(getattr(self, 'parse_errors', []))
        for directive in self.tts_directives:
            try:
                LOGGER.debug(f"generating tts mp3 for {directive.name}")
                directive_path = self.path + "/" + directive.name + "_t.mp3"
                spoken = directive.spoken
                clang = directive.lang
                if directive.lang != directive.to_lang:
                    translator = Translator()
                    res = translator.translate(directive.spoken, src=directive.lang, dest=directive.to_lang)
                    if inspect.iscoroutine(res):
                        res = asyncio.run(res)
                    spoken = res.text
                    clang = directive.to_lang
                tts = gTTS(spoken, lang=clang)
                tts.save(directive_path)
            except Exception as ex:
                msg = f"Error generating {directive.name}: {ex}"
                LOGGER.error(msg)
                errors.append(msg)
        if poly is not None:
            if errors:
                poly.Notices["tts_error"] = " | ".join(errors)
            else:
                poly.Notices.delete("tts_error")
    @staticmethod
    def make48K(path:str, temp_dir:str)-> bool:
        if path == None or temp_dir == None :
            return None

        filename=os.path.basename(path)
        path48=temp_dir+"/iox48."+filename
        if not os.path.exists(path48):
        #we have a tts file that we need to convert
            pd = AudioSegment.from_file(path)
            pd=pd.set_frame_rate(48000)
            pd.export(path48, format="mp3")
            pd = None
        return path48 

