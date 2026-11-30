import AsyncStorage from '@react-native-async-storage/async-storage';

import * as Speech from 'expo-speech';
import Wearables from './modules/ragvr-wearables/src';
import React, { useEffect, useState } from 'react';
import { ActivityIndicator, KeyboardAvoidingView, Platform, Pressable, ScrollView, StatusBar, StyleSheet, Switch, Text, TextInput, View } from 'react-native';

type Citation = Record<string, unknown>;
type ScanResponse = { answer?: string; message?: string; citations?: Citation[]; detail?: string; error?: string };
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
      if (message.toLowerCase().includes('session: started') || message.toLowerCase().includes('camera and speech are ready')) setConnected(true);
      const registrationMessage = message.toUpperCase();
      if (registrationMessage.includes('UNREGISTERED')) setRegistered(false);
      else if (registrationMessage.includes('REGISTERED')) setRegistered(true);
    });
    const transcriptSub = Wearables.addListener('onTranscript', (event: { text?: string }) => {
      const spoken = (event?.text || '').trim();
      if (!spoken) return;
      setQuestion(spoken);
      if (handsFree) void askWithPhoto(spoken);
      else setStatus('Heard your question. Tap Capture + ask to send it with a photo.');
    });
    return () => { statusSub.remove(); transcriptSub.remove(); };
  }, [handsFree, backendUrl, token]);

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
  async function connect() {
    if (!isPcPreview && !normalizedUrl().startsWith('https://')) { setStatus('Save a public HTTPS RAG backend URL before connecting.'); return; }
    try { setStatus('Starting glasses connection…'); await Wearables.connect(); setConnected(true); }
    catch (error) { setConnected(false); setStatus(error instanceof Error ? error.message : 'Could not connect to the glasses.'); }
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
    if (busy) return;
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
  const [palletId, setPalletId] = useState('');
  const [lot, setLot] = useState('');
  const [expiry, setExpiry] = useState('');
  const [temperature, setTemperature] = useState('');
  const [indicator, setIndicator] = useState<'clear' | 'tripped' | 'unreadable'>('unreadable');

  const [labelPhoto, setLabelPhoto] = useState<{jpeg: string; scope: string; observations: any} | null>(null);
  const inspectionScope = JSON.stringify([normalizedUrl(), token, orderId, palletId]);
  async function readLabel() {
    if (busy || !normalizedUrl().startsWith('https://') || !token.trim() || !orderId.trim() || !palletId.trim()) {
      setStatus('Enter the HTTPS server, receiving credential, order and pallet first.');
      return;
    }
    setBusy(true);
    setLabelPhoto(null); setLot(''); setExpiry(''); setIndicator('unreadable');
    try {
      const jpeg = (await Wearables.capturePhoto()).split(',').pop() || '';
      const orderUrl = normalizedUrl() + '/api/v1/packs/cold_chain/orders/' + encodeURIComponent(orderId.trim()) + '/pallets/' + encodeURIComponent(palletId.trim().toUpperCase()) + '/extract';
      const response = await fetch(orderUrl, {
        method: 'POST', headers: {'Content-Type': 'application/json', Authorization: 'Bearer ' + token.trim(), 'X-VR-Token': token.trim()},
        body: JSON.stringify({id: Date.now().toString(16).padStart(8,'0') + '-0000-4000-8000-' + Math.random().toString(16).slice(2).padEnd(12,'0').slice(0,12), jpeg})
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'Label reading unavailable.');
      const observations = result.observations || {};
      setLabelPhoto({jpeg, scope: inspectionScope, observations});
      setLot(observations.lot_number || ''); setExpiry(observations.expiry_date || '');
      setIndicator(observations.temp_strip_state === 'RED_BREACHED' ? 'tripped' : observations.temp_strip_state ? 'clear' : 'unreadable');
      setStatus('OCR confidence ' + Math.round((observations.ocr_confidence || 0) * 100) + '%. Strip: ' + (observations.temp_strip_state || 'unreadable') + '. Confirm readings before submitting.');
    } catch (error) { setStatus(error instanceof Error ? error.message : 'Read failed.'); }
    finally { setBusy(false); }
  }

  async function inspectPallet() {
    if (busy || isPcPreview) return;
    const url = normalizedUrl();
    const pallet = palletId.trim().toUpperCase();
    if (!url.startsWith('https://') || !token.trim() || !orderId.trim() || !pallet) {
      setStatus('Enter an HTTPS backend, receiving key, order ID and pallet ID.');
      return;
    }
    const reading = temperature.trim() ? Number(temperature.trim()) : null;
    if (reading !== null && !Number.isFinite(reading)) {
      setStatus('Enter a numeric temperature or leave it empty for QA review.');
      return;
    }
    setBusy(true);
    const endpoint = url + '/api/v1/packs/cold_chain/orders/' + encodeURIComponent(orderId.trim());
    const headers = {'X-VR-Token': token.trim(), Authorization: 'Bearer ' + token.trim(), 'Content-Type': 'application/json'};
    try {
      const current = await fetch(endpoint, {headers});
      if (!current.ok) throw new Error('Cannot open order (HTTP ' + current.status + ').');
      const order = await current.json();
      if (order.pallets[pallet]?.status !== 'pending') throw new Error('Select a pending pallet on this order.');
      setStatus('Capturing label evidence…');
      const image = labelPhoto?.scope === inspectionScope ? labelPhoto.jpeg : await Wearables.capturePhoto();
      const jpeg = image.replace(/^data:image\/jpeg;base64,/i, '');
      const extracted = labelPhoto?.scope === inspectionScope ? labelPhoto.observations : null;
      const observations = extracted ? {
        ...extracted, lot_number: lot.trim() || null, expiry_date: expiry.trim() || null,
        manual_temp_c: reading, temp_strip_state: indicator === 'clear' ? (extracted.temp_strip_state || 'UNREADABLE') : indicator === 'tripped' ? 'RED_BREACHED' : 'UNREADABLE',
        source: 'CAMERA_OCR'
      } : null;
      const response = await fetch(endpoint + '/pallets/' + encodeURIComponent(pallet) + '/inspect', {
        method: 'PUT', headers, body: JSON.stringify({revision: order.revision, jpeg, observations,
          evidence_source: 'GLASSES_COMPANION', indicator: observations ? undefined : indicator})
      });
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.error === 'string' ? result.error : 'Inspection failed (HTTP ' + response.status + ').');
      const record = result.pallets[pallet];
      const message = pallet + ': ' + record.status + '. ' + record.inspection.hold_reasons.join('. ');
      setStatus(message);
      Speech.speak(message);
      setLabelPhoto(null); setLot(''); setExpiry(''); setTemperature(''); setIndicator('unreadable'); setPalletId('');
    } catch (error) { setStatus(error instanceof Error ? error.message : 'Inspection failed.'); }
    finally { setBusy(false); }
  }
  async function disconnect() {
    try { await Wearables.disconnect(); setConnected(false); }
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
          <TextInput style={s.input} value={backendUrl} onChangeText={(v) => { setBackendUrl(v); setSaved(false); }} autoCapitalize="none" keyboardType="url" placeholder="https://your-rag-server.example" placeholderTextColor="#718078" />
          <TextInput style={s.input} value={token} onChangeText={setToken} autoCapitalize="none" secureTextEntry placeholder="Optional X-VR-Token (kept in memory)" placeholderTextColor="#718078" />
          <View style={s.row}><Button label={saved ? 'Saved' : 'Save URL'} kind="light" onPress={saveBackend} /><Button label="Check backend" kind="outline" onPress={checkBackend} /></View>
        </View>
        <View style={s.card}>
          <Heading index="02" title="Pair your glasses" />
          <Text style={s.help}>Pair them in Meta AI and enable Developer Mode before connecting.</Text>
          <Button label={isPcPreview ? (registered ? 'Registration simulated' : 'Simulate registration') : (registered ? 'Meta AI app registered' : 'Register with Meta AI')} kind="dark" onPress={register} />
          <View style={s.row}><Button label={isPcPreview ? (connected ? 'Simulated connection' : 'Simulate connection') : (connected ? 'Connected' : 'Connect glasses')} kind="light" disabled={connected} onPress={connect} /><Button label="Disconnect" kind="outline" disabled={!connected} onPress={disconnect} /></View>
          <View style={s.toggleRow}>
            <View style={s.toggleCopy}><Text style={s.toggleTitle}>Hands-free questions</Text><Text style={s.helpSmall}>Each final spoken question captures one fresh photo and sends it to your backend.</Text></View>
            <Switch value={handsFree} onValueChange={setHandsFree} trackColor={{ false: '#d5ddd8', true: '#91c6a4' }} thumbColor={handsFree ? '#206b45' : '#f8faf8'} />
          </View>
        </View>
        <View style={s.card}>
          <Heading index="03" title="Ask with a photo" />
          <Text style={s.help}>A photo is taken only when you tap below or enable hands-free questions.</Text>
          <TextInput style={[s.input, s.question]} value={question} onChangeText={setQuestion} multiline placeholder="Ask about what the glasses can see…" placeholderTextColor="#718078" />
          <Button label={isPcPreview ? 'Show sample answer' : busy ? 'Working…' : 'Capture + ask'} kind="green" disabled={busy} onPress={() => askWithPhoto()} />
          {busy && <ActivityIndicator style={s.spinner} color="#206b45" />}
          <View style={s.answerBox}>
            <Text style={s.answerLabel}>RAG-VR-AI RESPONSE</Text><Text style={s.answer}>{answer}</Text>
            {citations.map((source, i) => <Text key={`${source}-${i}`} style={s.citation}>↳ {source}</Text>)}
          </View>
        </View>
        <View style={s.card}>
          <Heading index="04" title="Cold-chain receiving" />
          <Text style={s.help}>Use your receiving key in the backend settings. Confirm the label readings before attaching a glasses photo.</Text>
          <TextInput style={s.input} placeholder="Order ID" value={orderId} onChangeText={setOrderId} />
          <TextInput style={s.input} placeholder="Pallet ID" value={palletId} onChangeText={setPalletId} />
          <Button label="Read label and strip color" kind="light" disabled={busy || !connected || isPcPreview} onPress={readLabel} />
          <TextInput style={s.input} placeholder="Lot on label" value={lot} onChangeText={setLot} />
          <TextInput style={s.input} placeholder="Expiry (YYYY-MM-DD)" value={expiry} onChangeText={setExpiry} />
          <TextInput style={s.input} placeholder="Measured temperature (°C)" value={temperature} onChangeText={setTemperature} />
          <Text style={s.help}>Observed indicator: {indicator}</Text>
          <View style={s.row}>{(['clear','tripped','unreadable'] as const).map(value =>
            <Button key={value} label={value} kind={indicator === value ? 'green' : 'outline'} onPress={() => setIndicator(value)} />)}</View>
          <Button label="Capture evidence and submit" kind="dark" disabled={busy || !connected || isPcPreview} onPress={inspectPallet} />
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
