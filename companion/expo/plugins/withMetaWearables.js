const { withAndroidManifest } = require('expo/config-plugins');
module.exports = function withMetaWearables(config) {
  return withAndroidManifest(config, (mod) => {
    const app = mod.modResults.manifest.application?.[0];
    if (!app) throw new Error('Android application entry is missing');
    const permissions = mod.modResults.manifest['uses-permission'] || (mod.modResults.manifest['uses-permission'] = []);
    const scanPermission = permissions.find((entry) => entry.$?.['android:name'] === 'android.permission.BLUETOOTH_SCAN');
    if (scanPermission) scanPermission.$['android:usesPermissionFlags'] = 'neverForLocation';
    const metadata = app['meta-data'] || (app['meta-data'] = []);
    const values = [
      ['com.meta.wearable.mwdat.APPLICATION_ID', process.env.MWDAT_APPLICATION_ID || '0'],
      ['com.meta.wearable.mwdat.CLIENT_TOKEN', process.env.MWDAT_CLIENT_TOKEN || '0'],
      ['com.meta.wearable.mwdat.ANALYTICS_OPT_OUT', 'true'],
    ];
    for (const [name, value] of values) {
      const item = metadata.find((entry) => entry.$?.['android:name'] === name);
      if (item) item.$['android:value'] = value;
      else metadata.push({ $: { 'android:name': name, 'android:value': value } });
    }
    const main = (app.activity || []).find((item) => item.$?.['android:name'] === '.MainActivity');
    if (main) {
      main.$['android:launchMode'] = 'singleTask';
      main['intent-filter'] = main['intent-filter'] || [];
      const hasCallback = main['intent-filter'].some((filter) => (filter.data || []).some((data) => data.$?.['android:scheme'] === 'ragvrwearables'));
      if (!hasCallback) main['intent-filter'].push({
        action: [{ $: { 'android:name': 'android.intent.action.VIEW' } }],
        category: [
          { $: { 'android:name': 'android.intent.category.DEFAULT' } },
          { $: { 'android:name': 'android.intent.category.BROWSABLE' } },
        ],
        data: [{ $: { 'android:scheme': 'ragvrwearables' } }],
      });
    }
    return mod;
  });
};
