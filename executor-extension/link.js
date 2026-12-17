"use strict";
function connectMock(secret, emit, disconnected, client) {
  const socket = new WebSocket("ws://127.0.0.1:8769");
  socket.binaryType = "arraybuffer";
  const enc = new TextEncoder(),
    dec = new TextDecoder();
  const key = crypto.subtle.importKey(
    "raw",
    Uint8Array.from(atob(secret), (c) => c.charCodeAt(0)),
    "AES-GCM",
    false,
    ["encrypt", "decrypt"],
  );
  let challenge,
    rx = 0,
    tx = 0,
    reads = Promise.resolve(),
    writes = Promise.resolve(),
    heartbeat,
    last = Date.now(),
    open = false;
  const params = (iv, side, n) => ({
    name: "AES-GCM",
    iv,
    additionalData: enc.encode("QD1/" + challenge + "/" + side + "/" + n),
  });
  function send(msg) {
    if (!challenge || socket.readyState !== 1) return;
    const sent = Date.now();
    writes = writes
      .then(async () => {
        const iv = crypto.getRandomValues(new Uint8Array(12));
        const data = await crypto.subtle.encrypt(
          params(iv, "client", ++tx),
          await key,
          enc.encode(JSON.stringify({ ...msg, sent })),
        );
        const bytes = new Uint8Array(12 + data.byteLength);
        bytes.set(iv);
        bytes.set(new Uint8Array(data), 12);
        socket.send(bytes);
      })
      .catch(() => socket.close());
  }
  const done = new Set();
  socket.onmessage = ({ data }) => {
    const received = Date.now();
    reads = reads
      .then(async () => {
        if (!challenge) {
          if (typeof data !== "string" || !/^([a-f0-9]{48})$/.test(data))
            throw Error();
          challenge = data;
          send({ op: "hello", client });
          heartbeat = setInterval(
            () =>
              Date.now() - last > 4000 ? socket.close() : send({ op: "ping" }),
            1000,
          );
          return;
        }
        const plain = await crypto.subtle.decrypt(
          params(data.slice(0, 12), "server", ++rx),
          await key,
          data.slice(12),
        );
        const state = JSON.parse(dec.decode(plain));
        last = Date.now();
        open = true;
        if (Math.abs(last - state.wall) > 3500) throw Error();
        for (const s of state.seen) {
          if (
            !s._receipt &&
            !done.has(s.signal_id) &&
            state.mode !== "OFF" &&
            s._sent &&
            received - s._sent < 3000
          ) {
            done.add(s.signal_id);
            send({ op: "ack", id: s.signal_id, received });
          }
        }
        emit(state);
      })
      .catch(() => socket.close());
  };
  socket.onclose = (e) => {
    clearInterval(heartbeat);
    disconnected(e.code, open);
  };
  return { send, close: () => socket.close() };
}
