console.log("kill: sending SIGKILL to self");
process.kill(process.pid, "SIGKILL");
await Bun.sleep(1000);
