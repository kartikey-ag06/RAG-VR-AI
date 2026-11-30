import AsyncStorage from '@react-native-async-storage/async-storage';

import * as Speech from 'expo-speech';
import Wearables, { type ReceivingFrame } from './modules/ragvr-wearables/src';
import React, { useEffect, useState } from 'react';
import { ActivityIndicator, KeyboardAvoidingView, Platform, Pressable, ScrollView, StatusBar, StyleSheet, Switch, Text, TextInput, View } from 'react-native';

type Citation = Record<string, unknown>;
type ScanResponse = { answer?: string; message?: string; citations?: Citation[]; detail?: string; error?: string };
const warehouseZones = ['CHILLED_2_TO_8C', 'SUBZERO_MINUS_20C'] as const;
const strips = ['WHITE', 'GREEN', 'INTACT', 'RED_BREACHED', 'UNREADABLE'] as const;
type Zone = typeof warehouseZones[number];
type Strip = typeof strips[number];
type ReceivingOrder = {id: string; number: string; revision: number; session_summary?: {
  id: string; capture_mode?: string; active_pallet_id: string | null; pallet_index: number | null; total: number;
}};
type LabelRead = {quality: {accepted: boolean; reason?: string}; observations?: {
  sku?: string; lot_number?: string; expiry_date?: string; ocr_confidence?: number;
}};
type HeadsetResult = {order: ReceivingOrder; verification: {hud: {headline: string; speech: string}}};
export default function App() {
  const isPcPreview = Platform.OS === 'web';
  const [backendUrl, setBackendUrl] = useState('');
  const [token, setToken] = useState('');
  const [question, setQuestion] = useState('');
  const [status, setStatus] = useState(Platform.OS === 'web' ? 'PC preview only. Glasses and backend are simulated.' : 'Set your RAG-VR-AI backend URL to get started.');
  const [answer, setAnswer] = useState('Your answer and document sources will appear here.');
  const [citations, setCitations] = useState<string[]>([]);
  const [handsFree, setHandsFree] = useState(false);
  const [busy, setBusy] = useState(false);
  const [connected, setConnected] = useState(false);
  const [receivingMode, setReceivingMode] = useState(false);
  const [registered, setRegistered] = useState(false);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    AsyncStorage.getItem('ragvr.backendUrl').then((value) => { if (value) { setBackendUrl(value); setSaved(true); } }).catch(() => setStatus('Could not load saved settings.'));
    try {
      const registrationState = Wearables.getRegistrationState().toUpperCase();
      setRegistered(registrationState.includes('REGISTERED') && !registrationState.includes('UNREGISTERED'));
    } catch { /* Wait for a fresh EAS development build. */ }
    const statusSub = Wearables.addListener('onStatus', (event: { message?: string }) => {
      const message = event?.message || 'Glasses status changed.';
      setStatus(message);
      if (message.toLowerCase().includes('disconnected')) setConnected(false);
      if (message.toLowerCase().includes('session: started')) setConnected(true);
      const registrationMessage = message.toUpperCase();
      if (registrationMessage.includes('UNREGISTERED')) setRegistered(false);
      else if (registrationMessage.includes('REGISTERED')) setRegistered(true);
    });
    const transcriptSub = Wearables.addListener('onTranscript', (event: { text?: string }) => {
      const spoken = (event?.text || '').trim();
      if (!spoken || receivingMode) return;
      setQuestion(spoken);
      if (handsFree) void askWithPhoto(spoken);
      else setStatus('Heard your question. Tap Capture + ask to send it with a photo.');
    });
    return () => { statusSub.remove(); transcriptSub.remove(); };
  }, [handsFree, backendUrl, token, receivingMode]);

  const normalizedUrl = () => backendUrl.trim().replace(/\/$/, '');
  async function saveBackend() {
    const url = normalizedUrl();
    if (!url.startsWith('https://')) { setStatus('Enter your public HTTPS backend URL.'); return; }
    try { await AsyncStorage.setItem('ragvr.backendUrl', url); setBackendUrl(url); setSaved(true); setStatus('Backend URL saved on this phone.'); }
    catch { setStatus('Could not save the backend URL.'); }
  }
  async function checkBackend() {
    const url = normalizedUrl();
    if (!url.startsWith('https://')) { setStatus('Enter your public HTTPS backend URL first.'); return; }
    setBusy(true); setStatus('Checking RAG-VR-AI…');
    try {
      const response = await fetch(`${url}/api/v1/health`);
      if (!response.ok) throw new Error(`Backend returned HTTP ${response.status}.`);
      const health = await response.json();
      setStatus(typeof health.documents === 'number' ? `Backend online · ${health.documents} documents available.` : 'Backend online.');
    } catch (error) { setStatus(`Backend check failed: ${error instanceof Error ? error.message : 'network error'}`); }
    finally { setBusy(false); }
  }
  async function register() {
    try { setStatus('Opening Meta AI to register this app…'); await Wearables.register(); }
    catch (error) { setStatus(error instanceof Error ? error.message : 'Could not start Meta registration.'); }
  }
  async function connect(forReceiving = false) {
    if (!isPcPreview && !normalizedUrl().startsWith('https://')) { setStatus('Save a public HTTPS RAG backend URL before connecting.'); return; }
    setReceivingMode(forReceiving);
    setBusy(true);
    try { setStatus('Starting glasses connection…'); await Wearables.connect(forReceiving); setConnected(true); }
    catch (error) { setConnected(false); setStatus(error instanceof Error ? error.message : 'Could not connect to the glasses.'); }
    finally { setBusy(false); }
  }
  async function askWithPhoto(text = question) {
    const prompt = text.trim() || 'What am I looking at?';
    if (isPcPreview) {
      setAnswer('PC preview sample response for: "' + prompt + '". This is not a glasses capture or RAG result.');
      setCitations(['Sample source · preview only']);
      setStatus('PC preview: camera, speech, and backend calls are disabled.');
      return;
    }
    const url = normalizedUrl();
    if (!url.startsWith('https://')) { setStatus('Set and save your public HTTPS backend URL first.'); return; }
    if (busy || receivingMode) return;
    setBusy(true); setStatus('Capturing one photo from the glasses…'); setCitations([]);
    try {
      const image = await Wearables.capturePhoto();
      setStatus('Sending the photo and question to RAG-VR-AI…');
      const headers: Record<string, string> = { 'Content-Type': 'application/json' };
      if (token.trim()) headers['X-VR-Token'] = token.trim();
      const response = await fetch(`${url}/api/v1/scan`, { method: 'POST', headers, body: JSON.stringify({ image, question: prompt, style: 'spoken' }) });
      const data = await response.json().catch(() => ({})) as ScanResponse;
      if (!response.ok) throw new Error(data.detail || data.error || `RAG server returned HTTP ${response.status}.`);
      const reply = data.answer || data.message || 'The server returned no answer.';
      const sources = (data.citations || []).map((item) => {
        const title = String(item.title || item.document || item.filename || '').trim();
        return title ? `${title}${item.page ? ` · page ${item.page}` : ''}` : '';
      }).filter(Boolean);
      setAnswer(reply); setCitations([...new Set(sources)]); setStatus('Answer received.');
      Speech.speak(reply.slice(0, 3500), { rate: 0.96 });
    } catch (error) { setStatus(`Request failed: ${error instanceof Error ? error.message : 'unknown error'}`); }
    finally { setBusy(false); }
  }
  const [orderId, setOrderId] = useState('');
  const [zone, setZone] = useState<Zone>(warehouseZones[0]);
  const [receiving, setReceiving] = useState<{scope: string; order: ReceivingOrder} | null>(null);
  const [publicKey, setPublicKey] = useState('');
  const [temperature, setTemperature] = useState('');
  const [indicator, setIndicator] = useState<Strip | null>(null);
  const [labelPhoto, setLabelPhoto] = useState<{frame: ReceivingFrame; read: LabelRead} | null>(null);
  const inspectionScope = JSON.stringify([normalizedUrl(), token.trim(), orderId.trim()]);
  const activeOrder = receiving?.scope === inspectionScope ? receiving.order : null;
  const session = activeOrder?.session_summary;
  const canCapture = connected && receivingMode && !isPcPreview;

  function clearCapture() {
    setLabelPhoto(null); setIndicator(null); setTemperature('');
  }

  async function receivingRequest<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
    const key = token.trim();
    const url = normalizedUrl() + '/api/v1/packs/cold_chain/orders/' + encodeURIComponent(orderId.trim());
    const response = await fetch(url + path, {
      method, headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + key, 'X-VR-Token': key},
      body: body === undefined ? undefined : JSON.stringify(body)
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.error === 'string' ? result.error : 'Receiving request failed (HTTP ' + response.status + ').');
    return result as T;
  }

  async function beginReceiving() {
    if (busy || !canCapture || !normalizedUrl().startsWith('https://') || !token.trim() || !orderId.trim()) {
      setStatus('Connect for receiving and enter the HTTPS server, receiving credential and order ID.');
      return;
    }
    setBusy(true); clearCapture();
    try {
      let order = await receivingRequest<ReceivingOrder>('');
      if (order.session_summary && order.session_summary.capture_mode !== 'HEADSET') {
        throw new Error('This PO has an existing web receiving session.');
      }
      if (!order.session_summary) order = await receivingRequest('/receiving-session', 'POST',
        {warehouse_zone: zone, capture_mode: 'HEADSET'});
      setReceiving({scope: inspectionScope, order});
      setStatus(order.session_summary?.active_pallet_id ? 'Headset receiving session ready.' : 'Receiving is complete.');
    } catch (error) { setStatus(error instanceof Error ? error.message : 'Could not open the receiving session.'); }
    finally { setBusy(false); }
  }

  async function readLabel() {
    const pallet = session?.active_pallet_id;
    if (busy || !canCapture || !activeOrder || !session || !pallet) return;
    setBusy(true); clearCapture();
    try {
      const frame = await Wearables.captureReceivingFrame(activeOrder.id, session.id, pallet);
      const read = await receivingRequest<LabelRead>('/pallets/' + encodeURIComponent(pallet) + '/headset/extract', 'POST', frame);
      if (!read.quality.accepted) { setStatus('Retake the glasses photo. Frame check: ' + read.quality.reason); return; }
      setLabelPhoto({frame, read});
      setStatus('Headset frame checked. Confirm the observed strip before submitting.');
    } catch (error) { setStatus(error instanceof Error ? error.message : 'Headset capture failed.'); }
    finally { setBusy(false); }
  }

  async function inspectPallet() {
    const pallet = session?.active_pallet_id;
    if (busy || !canCapture || !activeOrder || !session || !pallet || !labelPhoto || !indicator) return;
    const reading = temperature.trim() ? Number(temperature.trim()) : null;
    if (reading !== null && (!Number.isFinite(reading) || reading < -100 || reading > 80)) {
      setStatus('Enter a temperature between -100 and 80 °C.');
      return;
    }
    setBusy(true);
    try {
      const result = await receivingRequest<HeadsetResult>('/pallets/' + encodeURIComponent(pallet) + '/headset/inspect', 'PUT',
        {frame: labelPhoto.frame, revision: activeOrder.revision, strip_state: indicator, temperature_c: reading});
      setReceiving({scope: inspectionScope, order: result.order});
      setStatus(result.verification.hud.headline);
      Speech.speak(result.verification.hud.speech);
      clearCapture();
    } catch (error) { setStatus(error instanceof Error ? error.message : 'Inspection failed.'); }
    finally { setBusy(false); }
  }
  async function disconnect() {
    try { await Wearables.disconnect(); setConnected(false); setReceivingMode(false); clearCapture(); }
    catch (error) { setStatus(error instanceof Error ? error.message : 'Could not disconnect.'); }
  }

  return (
    <KeyboardAvoidingView style={s.page} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <StatusBar barStyle="light-content" />
      <ScrollView contentContainerStyle={s.content} keyboardShouldPersistTaps="handled">
        <View style={s.hero}>
          <Text style={s.eyebrow}>RAG-VR-AI  /  WEARABLES</Text>
          <Text style={s.title}>Ask what you see.</Text>
          <Text style={s.subtitle}>A private bridge between your Ray-Ban Meta glasses and your document knowledge base.</Text>
          <View style={s.pill}><View style={[s.dot, connected && s.dotOn]} /><Text style={s.pillText}>{isPcPreview ? 'PC UI PREVIEW' : connected ? 'GLASSES CONNECTED' : 'GLASSES NOT CONNECTED'}</Text></View>
        </View>
        {isPcPreview && <View style={s.previewNotice}><Text style={s.previewText}>PC-only UI preview · glasses, camera, speech, and backend calls are simulated.</Text></View>}
        <View style={s.card}>
          <Heading index="01" title="Your RAG backend" />
          <Text style={s.help}>Use the public HTTPS URL for your deployed RAG-VR-AI server.</Text>
          <TextInput style={s.input} value={backendUrl} editable={!busy} onChangeText={(v) => { setBackendUrl(v); setSaved(false); setReceiving(null); clearCapture(); }} autoCapitalize="none" keyboardType="url" placeholder="https://your-rag-server.example" placeholderTextColor="#718078" />
          <TextInput style={s.input} value={token} editable={!busy} onChangeText={value => { setToken(value); setReceiving(null); clearCapture(); }} autoCapitalize="none" secureTextEntry placeholder="Optional X-VR-Token (kept in memory)" placeholderTextColor="#718078" />
          <View style={s.row}><Button label={saved ? 'Saved' : 'Save URL'} kind="light" onPress={saveBackend} /><Button label="Check backend" kind="outline" onPress={checkBackend} /></View>
        </View>
        <View style={s.card}>
          <Heading index="02" title="Pair your glasses" />
          <Text style={s.help}>Pair them in Meta AI and enable Developer Mode before connecting.</Text>
          <Button label={isPcPreview ? (registered ? 'Registration simulated' : 'Simulate registration') : (registered ? 'Meta AI app registered' : 'Register with Meta AI')} kind="dark" onPress={register} />
          <View style={s.row}><Button label={isPcPreview ? (connected ? 'Simulated connection' : 'Simulate connection') : (connected ? 'Connected' : 'Connect glasses')} kind="light" disabled={connected || busy} onPress={() => connect()} /><Button label="Disconnect" kind="outline" disabled={!connected || busy} onPress={disconnect} /></View>
          <View style={s.toggleRow}>
            <View style={s.toggleCopy}><Text style={s.toggleTitle}>Hands-free questions</Text><Text style={s.helpSmall}>Each final spoken question captures one fresh photo and sends it to your backend.</Text></View>
            <Switch value={handsFree && !receivingMode} disabled={receivingMode} onValueChange={setHandsFree} trackColor={{ false: '#d5ddd8', true: '#91c6a4' }} thumbColor={handsFree ? '#206b45' : '#f8faf8'} />
          </View>
        </View>
        <View style={s.card}>
          <Heading index="03" title="Ask with a photo" />
          <Text style={s.help}>A photo is taken only when you tap below or enable hands-free questions.</Text>
          <TextInput style={[s.input, s.question]} value={question} onChangeText={setQuestion} multiline placeholder="Ask about what the glasses can see…" placeholderTextColor="#718078" />
          <Button label={isPcPreview ? 'Show sample answer' : busy ? 'Working…' : 'Capture + ask'} kind="green" disabled={busy || receivingMode} onPress={() => askWithPhoto()} />
          {busy && <ActivityIndicator style={s.spinner} color="#206b45" />}
          <View style={s.answerBox}>
            <Text style={s.answerLabel}>RAG-VR-AI RESPONSE</Text><Text style={s.answer}>{answer}</Text>
            {citations.map((source, i) => <Text key={`${source}-${i}`} style={s.citation}>↳ {source}</Text>)}
          </View>
        </View>
        <View style={s.card}>
          <Heading index="04" title="Cold-chain receiving" />
          <Text style={s.help}>Enroll the adapter in Admin Centre, then connect the glasses for receiving. Disconnect a question session before switching modes.</Text>
          <View style={s.row}>
            <Button label="Show enrollment key" kind="outline" disabled={isPcPreview || busy} onPress={async () => {
              try { setPublicKey(await Wearables.getReceivingPublicKey()); }
              catch (error) { setStatus(error instanceof Error ? error.message : 'Could not load the enrollment key.'); }
            }} />
            <Button label="Connect for receiving" kind="light" disabled={isPcPreview || connected || busy} onPress={() => connect(true)} />
          </View>
          {!!publicKey && <Text selectable style={s.help}>{publicKey}</Text>}
          <TextInput style={s.input} placeholder="Order ID" value={orderId} editable={!busy}
            onChangeText={value => { setOrderId(value); setReceiving(null); clearCapture(); }} />
          {!session && <View style={s.row}>{warehouseZones.map(value =>
            <Button key={value} label={value === warehouseZones[0] ? 'Chilled' : 'Sub-zero'}
              kind={zone === value ? 'green' : 'outline'} disabled={busy} onPress={() => setZone(value)} />)}</View>}
          <Button label="Start or resume receiving" kind="dark" disabled={busy || !canCapture} onPress={beginReceiving} />
          {session && <Text style={s.help}>{session.active_pallet_id
            ? `${activeOrder?.number} · ${session.active_pallet_id} · Pallet ${session.pallet_index} of ${session.total}`
            : 'All pallets inspected.'}</Text>}
          <Button label="Read label from glasses" kind="light" disabled={busy || !canCapture || !session?.active_pallet_id} onPress={readLabel} />
          {labelPhoto && session?.active_pallet_id && <>
            <Text style={s.help}>SKU {labelPhoto.read.observations?.sku || 'unread'} · Lot {labelPhoto.read.observations?.lot_number || 'unread'}
              {' · Expiry '}{labelPhoto.read.observations?.expiry_date || 'unread'}</Text>
            <TextInput style={s.input} placeholder="Measured temperature (°C)" value={temperature}
              editable={!busy} onChangeText={setTemperature} keyboardType="numbers-and-punctuation" />
            <Text style={s.help}>Confirm the observed strip</Text>
            {strips.map(value => <Button key={value} label={value.replace('_', ' ')}
              kind={indicator === value ? 'green' : 'outline'} disabled={busy} onPress={() => setIndicator(value)} />)}
            <Button label="Submit glasses inspection" kind="dark" disabled={busy || !canCapture || !indicator} onPress={inspectPallet} />
          </>}
        </View>        <View style={s.statusBox}><Text style={s.statusLabel}>STATUS</Text><Text style={s.status}>{status}</Text></View>
        <Text style={s.footer}>Photos are captured on request and sent to your configured backend. Model credentials stay on the server.</Text>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

function Heading({ index, title }: { index: string; title: string }) {
  return <View style={s.cardHeader}><Text style={s.cardIndex}>{index}</Text><Text style={s.cardTitle}>{title}</Text></View>;
}
function Button({ label, onPress, kind, disabled = false }: { label: string; onPress: () => void; kind: 'dark' | 'light' | 'outline' | 'green'; disabled?: boolean }) {
  return <Pressable accessibilityRole="button" disabled={disabled} onPress={onPress} style={({ pressed }) => [s.button, s[`button_${kind}`], disabled && s.buttonDisabled, pressed && !disabled && s.buttonPressed]}><Text style={[s.buttonText, kind === 'light' && s.buttonTextDark, kind === 'outline' && s.buttonTextOutline]}>{label}</Text></Pressable>;
}
const s = StyleSheet.create({
  page: { flex: 1, backgroundColor: '#F3F5F1' }, content: { paddingBottom: 38 },
  hero: { backgroundColor: '#102D25', paddingHorizontal: 24, paddingTop: 26, paddingBottom: 25, borderBottomLeftRadius: 26, borderBottomRightRadius: 26 },
  eyebrow: { color: '#A6C9B1', fontSize: 11, letterSpacing: 2, fontWeight: '800' }, title: { color: '#FAFCF8', fontSize: 32, fontWeight: '800', marginTop: 14 },
  subtitle: { color: '#C5D5CA', fontSize: 14, lineHeight: 21, marginTop: 7 },
  pill: { alignSelf: 'flex-start', flexDirection: 'row', alignItems: 'center', marginTop: 19, backgroundColor: '#1A4034', paddingVertical: 9, paddingHorizontal: 12, borderRadius: 99 },
  dot: { width: 7, height: 7, borderRadius: 4, backgroundColor: '#C28B45', marginRight: 8 }, dotOn: { backgroundColor: '#67D18C' }, pillText: { color: '#E0EEE4', fontSize: 10, fontWeight: '800', letterSpacing: 1 },
  card: { marginHorizontal: 16, marginTop: 15, padding: 18, borderRadius: 20, backgroundColor: '#FFFFFF', borderWidth: 1, borderColor: '#E3EAE4' },
  cardHeader: { flexDirection: 'row', alignItems: 'center', marginBottom: 9 }, cardIndex: { color: '#36805A', fontSize: 12, fontWeight: '900', marginRight: 10 }, cardTitle: { color: '#193A2D', fontSize: 17, fontWeight: '800' },
  help: { color: '#627268', fontSize: 13, lineHeight: 19, marginBottom: 12 }, helpSmall: { color: '#718078', fontSize: 11, lineHeight: 16 },
  input: { backgroundColor: '#F6F8F5', borderWidth: 1, borderColor: '#DFE7E0', color: '#18372B', borderRadius: 12, minHeight: 48, paddingHorizontal: 13, paddingVertical: 12, marginBottom: 9, fontSize: 14 }, question: { minHeight: 74, textAlignVertical: 'top' },
  row: { flexDirection: 'row', alignItems: 'center', gap: 9, marginTop: 4 }, button: { minHeight: 45, flexGrow: 1, flexBasis: 0, alignItems: 'center', justifyContent: 'center', borderRadius: 12, paddingHorizontal: 10, marginTop: 7 },
  button_dark: { backgroundColor: '#173C2E' }, button_light: { backgroundColor: '#E8F2EB' }, button_outline: { borderWidth: 1, borderColor: '#CBD8CE', backgroundColor: '#FFFFFF' }, button_green: { backgroundColor: '#317A50' },
  buttonDisabled: { opacity: 0.45 }, buttonPressed: { opacity: 0.78 }, buttonText: { color: '#FFFFFF', fontWeight: '800', fontSize: 13 }, buttonTextDark: { color: '#1C5035' }, buttonTextOutline: { color: '#3E5848' },
  toggleRow: { flexDirection: 'row', alignItems: 'center', borderTopWidth: 1, borderColor: '#E8EDE8', marginTop: 16, paddingTop: 14, gap: 10 }, toggleCopy: { flex: 1 }, toggleTitle: { color: '#193A2D', fontWeight: '800', fontSize: 14, marginBottom: 3 },
  spinner: { marginVertical: 12 }, answerBox: { backgroundColor: '#F5F8F4', borderRadius: 14, padding: 14, marginTop: 15, borderWidth: 1, borderColor: '#E4EBE5' }, answerLabel: { color: '#54705E', fontSize: 10, fontWeight: '900', letterSpacing: 1.4, marginBottom: 8 }, answer: { color: '#20372B', fontSize: 14, lineHeight: 21 }, citation: { color: '#52745D', fontSize: 12, lineHeight: 18, marginTop: 5, fontWeight: '600' },
  previewNotice: { marginHorizontal: 16, marginTop: 14, padding: 13, borderRadius: 13, backgroundColor: '#FFF3D9', borderWidth: 1, borderColor: '#EAD5A4' }, previewText: { color: '#72551F', fontSize: 12, lineHeight: 18, fontWeight: '700' },
  statusBox: { marginHorizontal: 16, marginTop: 15, borderRadius: 15, backgroundColor: '#E9EFEA', padding: 15 }, statusLabel: { color: '#597160', letterSpacing: 1.3, fontWeight: '900', fontSize: 10, marginBottom: 6 }, status: { color: '#30483A', fontSize: 13, lineHeight: 19 }, footer: { color: '#758078', fontSize: 11, lineHeight: 16, marginHorizontal: 23, marginTop: 14, textAlign: 'center' },
});
