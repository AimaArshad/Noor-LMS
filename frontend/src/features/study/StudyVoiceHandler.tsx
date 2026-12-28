import { useEffect, useMemo } from "react";

import * as studyApi from "@/api/study";
import {
  classroomIdFromPath,
  createStudyVoice,
  pauseAllAudio,
  whenSpeechSilent,
} from "@/features/study/studyVoice";
import { studyStore } from "@/features/study/studyStore";
import type { VoiceCommandResponse } from "@/voice/voiceClient";

interface Props {
  onCommand: (handler: (cmd: VoiceCommandResponse) => void) => () => void;
  speak: (text: string) => void;
  stopSpeaking: () => void;
  /** Make the next transcript the question and start listening. */
  listenForQuestion: () => void;
}

/** Mounted once inside VoiceProvider: runs the study voice commands. Renders nothing. */
export function StudyVoiceHandler({
  onCommand,
  speak,
  stopSpeaking,
  listenForQuestion,
}: Props) {
  const voice = useMemo(
    () =>
      createStudyVoice({
        speak,
        stopSpeech: stopSpeaking,
        pauseAudio: pauseAllAudio,
        whenSilent: () => whenSpeechSilent(),
        listenForQuestion,
        navigate: (path) => {
          void import("@/routes/index").then(({ router }) =>
            router.navigate(path),
          );
        },
        currentClassroomId: () => classroomIdFromPath(window.location.pathname),
        api: studyApi,
        store: studyStore,
      }),
    [speak, stopSpeaking, listenForQuestion],
  );

  useEffect(
    () => onCommand((cmd) => void voice.handle(cmd)),
    [onCommand, voice],
  );
  return null;
}
