type Listener = (event: { message?: string; text?: string }) => void;
const listeners = new Map<string, Set<Listener>>();
function emit(name: string, event: { message?: string; text?: string }) {
  listeners.get(name)?.forEach((listener) => listener(event));
}
const DesktopPreview = {
  getRegistrationState: () => 'UNREGISTERED',
  async register() { emit('onStatus', { message: 'Meta registration: REGISTERED (simulated PC preview).' }); return true; },
  async connect(_forReceiving: boolean) { emit('onStatus', { message: 'Glasses session: STARTED (PC simulation).' }); return true; },
  async capturePhoto() { throw new Error('Glasses camera is unavailable in the PC UI preview.'); },
  async getReceivingPublicKey() { throw new Error('Adapter enrollment requires the Android companion.'); },
  async captureReceivingFrame(_orderId: string, _sessionId: string, _palletId: string) {
    throw new Error('Headset receiving requires the Android companion.');
  },
  async disconnect() { emit('onStatus', { message: 'Glasses disconnected (PC preview).' }); return true; },
  addListener(name: string, listener: Listener) {
    const group = listeners.get(name) || new Set<Listener>();
    group.add(listener); listeners.set(name, group);
    return { remove: () => group.delete(listener) };
  },
};
export default DesktopPreview;
