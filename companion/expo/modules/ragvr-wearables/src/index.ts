import { requireNativeModule } from 'expo-modules-core';
export type ReceivingFrame = {
  id: string;
  session_id: string;
  source: 'GLASSES_COMPANION';
  jpeg: string;
  signature: string;
};
export type RagVrWearablesModule = {
  getRegistrationState(): string;
  register(): Promise<boolean>;
  connect(forReceiving: boolean): Promise<boolean>;
  capturePhoto(): Promise<string>;
  getReceivingPublicKey(): Promise<string>;
  captureReceivingFrame(orderId: string, sessionId: string, palletId: string): Promise<ReceivingFrame>;
  disconnect(): Promise<boolean>;
  addListener<EventName extends 'onStatus' | 'onTranscript'>(eventName: EventName, listener: EventName extends 'onStatus' ? (event: { message?: string }) => void : (event: { text?: string }) => void): { remove(): void };
};
export default requireNativeModule<RagVrWearablesModule>('RagVrWearables');
