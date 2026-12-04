const numbers = [1, 2, 3, 4];
const sum = numbers.reduce((total, value) => total + value, 0);
console.log(`bun-microkernel: hello sum=${sum} bun=${Bun.version}`);
