"use strict";

const ColdCompanion = (() => {
  const maxImageBytes = 12 * 1024 * 1024;
  let pending;

  function cancel(message = "Glasses capture cancelled.") {
    if (!pending) return;
    const request = pending;
    pending = undefined;
    clearTimeout(request.timer);
    request.reject(new Error(message));
  }

  function receive(id, jpeg) {
    if (pending?.id !== id) return false;
    if (typeof jpeg !== "string" || jpeg.length > maxImageBytes ||
        !/^data:image\/jpeg;base64,[a-z0-9+/=]+$/i.test(jpeg)) {
      cancel("The glasses companion did not return a supported JPEG.");
      return false;
    }
    const request = pending;
    pending = undefined;
    clearTimeout(request.timer);
    request.resolve(jpeg);
    return true;
  }

  function frame() {
    cancel();
    const native = window.webkit?.messageHandlers?.coldChainCompanion ?? window.ColdChainCompanion;
    if (typeof native?.postMessage !== "function") {
      return Promise.reject(new Error("Open this workspace in a connected glasses companion or import its photo."));
    }
    return new Promise((resolve, reject) => {
      const id = crypto.randomUUID();
      pending = { id, resolve, reject, timer: setTimeout(() => cancel("No frame arrived. Retry or import the companion photo."), 12000) };
      try {
        native.postMessage(JSON.stringify({ type: "cold-chain:capture", id }));
      } catch {
        cancel("The glasses companion could not be reached.");
      }
    });
  }

  const hasLivePreview = () => typeof window.ColdChainCompanion?.getStream === "function";

  async function livePreview() {
    const stream = await window.ColdChainCompanion.getStream();
    if (!(stream instanceof MediaStream)) {
      throw new Error("The glasses companion did not provide a video stream.");
    }
    stream.getAudioTracks().forEach((track) => { stream.removeTrack(track); track.stop(); });
    if (!stream.getVideoTracks().some((track) => track.readyState === "live")) {
      throw new Error("The glasses companion did not provide a live video track.");
    }
    return stream;
  }

  return Object.freeze({ frame, receive, cancel, hasLivePreview, livePreview, maxImageBytes });
})();

// A host WebView resolves a requested single-frame capture with its request ID.
window.coldChainReceiveFrame = ColdCompanion.receive;
