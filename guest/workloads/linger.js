// Stay up long enough for the host to talk to the guest agent, then exit cleanly.
console.log("linger: start");
await Bun.sleep(3000);
console.log("linger: done");
