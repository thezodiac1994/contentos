"use client";

/**
 * Browser WebAuthn JSON <-> ArrayBuffer helpers for navigator.credentials.create/get.
 * Uses only the standard browser WebAuthn API (no custom cryptography).
 */

export function base64urlToBuffer(base64url: string): ArrayBuffer {
  const pad = "=".repeat((4 - (base64url.length % 4)) % 4);
  const base64 = (base64url + pad).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) {
    bytes[i] = raw.charCodeAt(i);
  }
  return bytes.buffer;
}

export function bufferToBase64url(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let binary = "";
  for (let i = 0; i < bytes.byteLength; i++) {
    binary += String.fromCharCode(bytes[i]);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

export async function createPasskeyCredential(
  optionsJson: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  if (typeof window === "undefined" || !window.PublicKeyCredential) {
    throw new Error("This browser does not support passkeys (WebAuthn).");
  }
  const user = optionsJson.user as Record<string, unknown>;
  const exclude = (optionsJson.excludeCredentials as Array<Record<string, unknown>> | undefined) ?? [];

  const publicKey: PublicKeyCredentialCreationOptions = {
    ...(optionsJson as unknown as PublicKeyCredentialCreationOptions),
    challenge: base64urlToBuffer(String(optionsJson.challenge)),
    user: {
      ...(user as unknown as PublicKeyCredentialUserEntity),
      id: base64urlToBuffer(String(user.id)),
    },
    excludeCredentials: exclude.map((c) => ({
      ...(c as unknown as PublicKeyCredentialDescriptor),
      id: base64urlToBuffer(String(c.id)),
    })),
  };

  const cred = (await navigator.credentials.create({
    publicKey,
  })) as PublicKeyCredential | null;
  if (!cred) {
    throw new Error("Passkey registration was cancelled.");
  }
  const resp = cred.response as AuthenticatorAttestationResponse;
  return {
    id: cred.id,
    rawId: bufferToBase64url(cred.rawId),
    type: cred.type,
    response: {
      clientDataJSON: bufferToBase64url(resp.clientDataJSON),
      attestationObject: bufferToBase64url(resp.attestationObject),
      transports: typeof resp.getTransports === "function" ? resp.getTransports() : [],
    },
  };
}

export async function getPasskeyAssertion(
  optionsJson: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  if (typeof window === "undefined" || !window.PublicKeyCredential) {
    throw new Error("This browser does not support passkeys (WebAuthn).");
  }
  const allow = (optionsJson.allowCredentials as Array<Record<string, unknown>> | undefined) ?? [];

  const publicKey: PublicKeyCredentialRequestOptions = {
    ...(optionsJson as unknown as PublicKeyCredentialRequestOptions),
    challenge: base64urlToBuffer(String(optionsJson.challenge)),
    allowCredentials: allow.map((c) => ({
      ...(c as unknown as PublicKeyCredentialDescriptor),
      id: base64urlToBuffer(String(c.id)),
    })),
  };

  const cred = (await navigator.credentials.get({
    publicKey,
  })) as PublicKeyCredential | null;
  if (!cred) {
    throw new Error("Passkey sign-in was cancelled.");
  }
  const resp = cred.response as AuthenticatorAssertionResponse;
  return {
    id: cred.id,
    rawId: bufferToBase64url(cred.rawId),
    type: cred.type,
    response: {
      clientDataJSON: bufferToBase64url(resp.clientDataJSON),
      authenticatorData: bufferToBase64url(resp.authenticatorData),
      signature: bufferToBase64url(resp.signature),
      userHandle: resp.userHandle ? bufferToBase64url(resp.userHandle) : null,
    },
  };
}
