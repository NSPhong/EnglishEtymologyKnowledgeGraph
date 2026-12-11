/**
 * Voice Search (Web Speech API STT) & Pronunciation Audio / TTS Engine
 * Supports offline /vault/assets/audio/*.mp3 with automatic Web Speech TTS fallback (en-GB / en-US).
 */

import { api, resolveVaultAssetUrl } from './api.js';

let activeAudio = null;
let cachedVoices = [];
let playbackSeq = 0;

function refreshVoices() {
  if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
    cachedVoices = window.speechSynthesis.getVoices() || [];
  }
}

if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
  refreshVoices();
  if (typeof window.speechSynthesis.addEventListener === 'function') {
    window.speechSynthesis.addEventListener('voiceschanged', refreshVoices);
  } else {
    window.speechSynthesis.onvoiceschanged = refreshVoices;
  }
}

function rankVoiceQuality(voice) {
  const name = String(voice?.name || '');
  const isDesktop = /\bdesktop\b/i.test(name);
  if (!isDesktop && /aria|sonia|natural|neural|jenny|guy|ryan|libby/i.test(name)) {
    return 4; // Tier 1: Aria / Sonia / Natural / Neural
  }
  if (!isDesktop && /google/i.test(name)) {
    return 3; // Tier 2: Google voices
  }
  if (!isDesktop) {
    return 2; // Tier 3: Other non-Desktop system voices
  }
  return 1; // Tier 4: Legacy Microsoft Desktop voices pushed last
}

function pickHighestRankedVoice(candidates) {
  if (!candidates || !candidates.length) return null;
  const sorted = [...candidates].sort((a, b) => rankVoiceQuality(b) - rankVoiceQuality(a));
  return sorted[0];
}

function selectBestVoice(langCode = 'en-US') {
  if (!cachedVoices.length) refreshVoices();
  if (!cachedVoices.length) return null;

  const target = langCode.toLowerCase();
  const exact = cachedVoices.filter((v) => (v.lang || '').toLowerCase() === target);
  if (exact.length) {
    return pickHighestRankedVoice(exact);
  }

  const regional = cachedVoices.filter((v) => (v.lang || '').toLowerCase().startsWith(target));
  if (regional.length) {
    return pickHighestRankedVoice(regional);
  }

  const prefix = target.split('-')[0];
  const sameLang = cachedVoices.filter((v) => (v.lang || '').toLowerCase().startsWith(prefix));
  return pickHighestRankedVoice(sameLang);
}

/**
 * Cleans markdown formatting & morpheme hyphens for natural TTS reading.
 */
export function cleanTextForSpeech(rawText = '', isMorpheme = false) {
  let cleaned = String(rawText || '')
    // Convert [[node-id|label]] -> label, [[node-id]] -> node-id
    .replace(/\[\[([^\]|]+)\|([^\]]+)\]\]/g, '$2')
    .replace(/\[\[([^\]]+)\]\]/g, '$1')
    // Strip markdown bold / italic / code markers
    .replace(/\*\*([^*]+)\*\*/g, '$1')
    .replace(/\*([^*]+)\*/g, '$1')
    .replace(/`([^`]+)`/g, '$1')
    .trim();

  if (isMorpheme) {
    cleaned = cleaned.replace(/^[-–—]+|[-–—]+$/g, '').trim();
  }
  return cleaned;
}

export function stopAllAudio() {
  playbackSeq += 1;
  if (activeAudio) {
    try {
      activeAudio.pause();
      activeAudio.currentTime = 0;
    } catch {
      // Ignore audio cleanup error
    }
    activeAudio = null;
  }
  if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
    try {
      window.speechSynthesis.cancel();
    } catch {
      // Ignore synthesis cancel error
    }
  }
}

/**
 * Speaks arbitrary English text using Web Speech Synthesis (used as fallback & sentence reader).
 */
export function speakWithTts(text, lang = 'en-US', { rate = 0.96, onStart, onEnd, onError } = {}) {
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) {
    if (onError) onError('Trình duyệt hiện tại không hỗ trợ Web Speech TTS.');
    return false;
  }

  const clean = cleanTextForSpeech(text, false);
  if (!clean) return false;

  stopAllAudio();

  const utterance = new SpeechSynthesisUtterance(clean);
  utterance.lang = lang;
  utterance.rate = rate;
  const voice = selectBestVoice(lang);
  if (voice) {
    utterance.voice = voice;
  }

  utterance.onstart = () => {
    if (onStart) onStart();
  };
  utterance.onend = () => {
    if (onEnd) onEnd();
  };
  utterance.onerror = (evt) => {
    if (evt && evt.error === 'canceled') return;
    if (onEnd) onEnd();
    if (onError) onError('Không thể phát giọng đọc TTS.');
  };

  window.speechSynthesis.speak(utterance);
  return true;
}

function playAudioElementUrl(audioUrl, seqToken, { onStart, onEnd, onFail } = {}) {
  if (!audioUrl || seqToken !== playbackSeq) {
    if (seqToken === playbackSeq && onFail) onFail();
    return;
  }

  let failed = false;
  const failOnce = () => {
    if (failed) return;
    failed = true;
    if (activeAudio === audio) {
      activeAudio = null;
    }
    if (seqToken === playbackSeq && onFail) {
      onFail();
    }
  };

  let audio = null;
  try {
    audio = new Audio(audioUrl);
    activeAudio = audio;

    audio.onplay = () => {
      if (seqToken === playbackSeq && onStart) onStart();
    };
    audio.onended = () => {
      if (activeAudio === audio) activeAudio = null;
      if (seqToken === playbackSeq && onEnd) onEnd();
    };
    audio.onerror = () => {
      failOnce();
    };

    const playPromise = audio.play();
    if (playPromise && typeof playPromise.catch === 'function') {
      playPromise.catch(() => {
        failOnce();
      });
    }
  } catch {
    failOnce();
  }
}

/**
 * Speaks an example sentence via Backend Edge-TTS Vault MP3 cache (`en-US-AriaNeural`),
 * automatically falling back to browser Web Speech TTS when offline.
 */
export async function speakSentence(sentenceMarkdown, lang = 'en-US', callbacks = {}) {
  const { nodeId = '', onStart, onEnd, onError } = callbacks || {};
  const plain = cleanTextForSpeech(sentenceMarkdown, false);
  if (!plain) {
    if (onEnd) onEnd();
    return false;
  }

  stopAllAudio();
  const seqToken = playbackSeq;
  const accent = String(lang || 'en-US').toLowerCase().includes('gb') ? 'uk' : 'us';

  const fallbackOffline = () => {
    if (seqToken !== playbackSeq) return;
    speakWithTts(plain, lang, { rate: 0.95, onStart, onEnd, onError });
  };

  try {
    const res = await api.synthesizeTts({
      nodeId,
      text: sentenceMarkdown,
      accent,
      kind: 'example',
    });
    if (seqToken !== playbackSeq) return true;
    const targetUrl = resolveVaultAssetUrl(res.audio_path || res.url);
    playAudioElementUrl(targetUrl, seqToken, {
      onStart,
      onEnd,
      onFail: fallbackOffline,
    });
    return true;
  } catch {
    fallbackOffline();
    return true;
  }
}

/**
 * Plays local Vault pronunciation MP3/OGG if available (`node.audio_uk` / `node.audio_us`);
 * if missing, synthesizes & caches `<node_id>-<uk|us>.mp3` via Backend Edge-TTS (`en-US-AriaNeural`
 * / `en-GB-SoniaNeural`), falling back seamlessly to `window.speechSynthesis` when offline.
 */
export async function playNodePronunciation(
  node,
  accent = 'uk',
  { onStart, onEnd, onFallbackTts, onError } = {}
) {
  if (!node) return;
  const isUk = String(accent).toLowerCase() === 'uk';
  const normAccent = isUk ? 'uk' : 'us';
  const lang = isUk ? 'en-GB' : 'en-US';
  const fieldKey = isUk ? 'audio_uk' : 'audio_us';
  const audioField = node[fieldKey];
  const isMorpheme = ['prefix', 'root', 'suffix'].includes(node.type);
  const spokenTitle = cleanTextForSpeech(node.title || '', isMorpheme);

  if (!spokenTitle) {
    if (onEnd) onEnd();
    return;
  }

  stopAllAudio();
  const seqToken = playbackSeq;

  const fallbackToBrowserSpeech = () => {
    if (seqToken !== playbackSeq) return;
    if (onFallbackTts) onFallbackTts(lang);
    speakWithTts(spokenTitle, lang, {
      rate: isMorpheme ? 0.88 : 0.94,
      onStart,
      onEnd,
      onError,
    });
  };

  const synthesizeViaEdgeTts = async () => {
    if (seqToken !== playbackSeq) return;
    try {
      const res = await api.synthesizeTts({
        nodeId: node.id || '',
        text: spokenTitle,
        accent: normAccent,
        kind: 'word',
      });
      if (seqToken !== playbackSeq) return;
      if (res && res.audio_path) {
        node[fieldKey] = res.audio_path;
      }
      const cachedUrl = resolveVaultAssetUrl((res && (res.audio_path || res.url)) || '');
      playAudioElementUrl(cachedUrl, seqToken, {
        onStart,
        onEnd,
        onFail: fallbackToBrowserSpeech,
      });
    } catch {
      fallbackToBrowserSpeech();
    }
  };

  if (audioField && String(audioField).trim()) {
    const existingUrl = resolveVaultAssetUrl(audioField);
    if (existingUrl) {
      playAudioElementUrl(existingUrl, seqToken, {
        onStart,
        onEnd,
        onFail: synthesizeViaEdgeTts,
      });
      return;
    }
  }

  await synthesizeViaEdgeTts();
}

/**
 * Voice Search Controller wrapping SpeechRecognition / webkitSpeechRecognition
 */
export class VoiceSearchController {
  constructor({ lang = 'en-US', onListeningChange, onInterimTranscript, onFinalTranscript, onError } = {}) {
    this.lang = lang;
    this.onListeningChange = onListeningChange;
    this.onInterimTranscript = onInterimTranscript;
    this.onFinalTranscript = onFinalTranscript;
    this.onError = onError;

    this.RecognitionClass =
      typeof window !== 'undefined'
        ? window.SpeechRecognition || window.webkitSpeechRecognition || null
        : null;

    this.recognition = null;
    this.isListening = false;
  }

  isSupported() {
    return Boolean(this.RecognitionClass);
  }

  toggle() {
    if (this.isListening) {
      this.stop();
    } else {
      this.start();
    }
  }

  start() {
    if (!this.RecognitionClass) {
      if (this.onError) {
        this.onError(
          'Trình duyệt này chưa hỗ trợ Nhận diện Giọng nói (Web Speech API). Vui lòng dùng Chrome hoặc Microsoft Edge.'
        );
      }
      return false;
    }

    if (this.isListening) {
      this.stop();
    }

    try {
      const rec = new this.RecognitionClass();
      rec.lang = this.lang;
      rec.continuous = false;
      rec.interimResults = true;
      rec.maxAlternatives = 4;

      let receivedFinal = false;
      let latestInterim = '';

      rec.onstart = () => {
        this.isListening = true;
        if (this.onListeningChange) this.onListeningChange(true);
      };

      rec.onresult = (event) => {
        let interimTranscript = '';
        let finalTranscript = '';
        const alternatives = [];

        for (let i = event.resultIndex; i < event.results.length; i += 1) {
          const result = event.results[i];
          const primary = result[0] ? result[0].transcript : '';
          if (result.isFinal) {
            finalTranscript += primary;
            for (let a = 0; a < result.length; a += 1) {
              const altText = String(result[a].transcript || '')
                .trim()
                .replace(/[.?!,;:]+$/g, '');
              if (altText && !alternatives.includes(altText)) {
                alternatives.push(altText);
              }
            }
          } else {
            interimTranscript += primary;
          }
        }

        if (interimTranscript) {
          latestInterim = interimTranscript.trim().replace(/[.?!,;:]+$/g, '');
          if (this.onInterimTranscript) {
            this.onInterimTranscript(latestInterim);
          }
        }

        if (finalTranscript) {
          receivedFinal = true;
          const cleanFinal = finalTranscript.trim().replace(/[.?!,;:]+$/g, '');
          if (this.onFinalTranscript && cleanFinal) {
            this.onFinalTranscript(cleanFinal, alternatives);
          }
        }
      };

      rec.onerror = (event) => {
        this.isListening = false;
        if (this.onListeningChange) this.onListeningChange(false);

        const code = event ? event.error : 'unknown';
        if (code === 'aborted') return;

        let msg = 'Không thể nhận diện giọng nói. Vui lòng thử lại.';
        if (code === 'not-allowed' || code === 'service-not-allowed') {
          msg = 'Quyền truy cập Micro bị chặn. Hãy cấp quyền Microphone trên thanh địa chỉ trình duyệt.';
        } else if (code === 'audio-capture') {
          msg = 'Không tìm thấy thiết bị Micro trên máy của bạn.';
        } else if (code === 'no-speech') {
          msg = 'Chưa nghe rõ từ tiếng Anh nào — hãy bấm 🎤 và đọc rõ từ hoặc cụm từ.';
        } else if (code === 'network') {
          msg = 'Dịch vụ nhận diện giọng nói của trình duyệt cần kết nối mạng (hoặc nhập từ trực tiếp vào ô tìm kiếm).';
        }
        if (this.onError) this.onError(msg);
      };

      rec.onend = () => {
        const wasListening = this.isListening;
        this.isListening = false;
        if (this.onListeningChange) this.onListeningChange(false);
        if (wasListening && !receivedFinal && latestInterim && this.onFinalTranscript) {
          this.onFinalTranscript(latestInterim, [latestInterim]);
        }
      };

      this.recognition = rec;
      rec.start();
      return true;
    } catch {
      this.isListening = false;
      if (this.onListeningChange) this.onListeningChange(false);
      if (this.onError) {
        this.onError('Không thể khởi động Micro. Vui lòng kiểm tra quyền trình duyệt.');
      }
      return false;
    }
  }

  stop() {
    if (this.recognition) {
      try {
        this.recognition.stop();
      } catch {
        // Ignore stop errors
      }
    }
    this.isListening = false;
    if (this.onListeningChange) this.onListeningChange(false);
  }
}
