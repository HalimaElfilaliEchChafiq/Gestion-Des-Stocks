// Alpine reads every name of the browser when it loads, to keep them out of its expressions. Reading
// the Fenced Frame API prints a deprecation warning, and nothing here uses it, so it is removed first.
for (const name of Object.getOwnPropertyNames(globalThis)) {
  if (/fence/i.test(name)) Reflect.deleteProperty(globalThis, name);
}

export {};
