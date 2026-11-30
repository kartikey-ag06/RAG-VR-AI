import { requireNativeModule } from 'expo-modules-core';
export type RagVrWearablesModule = {
  getRegistrationState(): string;
  register(): Promise<boolean>;
  connect(): Promise<boolean>;
  capturePhoto(): Promise<string>;
  disconnect(): Promise<boolean>;
  addListener<EventName extends 'onStatus' | 'onTranscript'>(eventName: EventName, listener: EventName extends 'onStatus' ? (event: { message?: string }) => void : (event: { text?: string }) => void): { remove(): void };
};
export default requireNativeModule<RagVrWearablesModule>('RagVrWearables');
