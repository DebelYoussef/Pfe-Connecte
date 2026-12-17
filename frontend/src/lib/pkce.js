function secureRandomBytes(length) {
  if (!window.isSecureContext || !window.crypto?.getRandomValues) {
    throw new Error("La connexion sécurisée HTTPS ou localhost est requise.");
  }
  const bytes = new Uint8Array(length);
  window.crypto.getRandomValues(bytes);
  return bytes;
}

function base64Url(bytes) {
  let binary = "";
  bytes.forEach((byte) => {
    binary += String.fromCharCode(byte);
  });
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function createCodeVerifier() {
  return base64Url(secureRandomBytes(48)).slice(0, 64).padEnd(64, "A");
}

export async function createCodeChallenge(verifier) {
  if (!window.isSecureContext || !window.crypto?.subtle) {
    throw new Error("La connexion sécurisée HTTPS ou localhost est requise.");
  }
  const digest = await window.crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(verifier),
  );
  return base64Url(new Uint8Array(digest));
}

export function randomState() {
  return base64Url(secureRandomBytes(32));
}
