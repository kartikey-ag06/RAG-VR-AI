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
  startReceivingSpeech(): Promise<boolean>;
  stopReceivingSpeech(): Promise<boolean>;
  saveQueuedInspection(payload: string): Promise<boolean>;
  listQueuedInspections(orderId: string): Promise<string>;
  removeQueuedInspection(id: string): Promise<boolean>;
  saveReceivingContext(orderId: string, payload: string): Promise<boolean>;
  getReceivingContext(orderId: string): Promise<string | null>;
  scanBleLoggers(): Promise<string>;
  readBleLogger(address: string, serviceUuid: string, characteristicUuid: string): Promise<string>;
  disconnect(): Promise<boolean>;
  addListener<EventName extends 'onStatus' | 'onTranscript'>(eventName: EventName, listener: EventName extends 'onStatus' ? (event: { message?: string }) => void : (event: { text?: string }) => void): { remove(): void };
};
export default requireNativeModule<RagVrWearablesModule>('RagVrWearables');
