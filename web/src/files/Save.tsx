/** Save to Files: an email's attachment, copied into a folder the person chooses. */

import { Button, Modal } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { ApiError, api, type Attachment } from '../api';
import { describe } from '../ui';
import { FilesPicker } from './Picker';

export function SaveToFiles({ box, attachment, onClose }: { box: string; attachment: Attachment; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [clash, setClash] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const save = async (folder: string, onClash: 'ask' | 'replace' | 'keep' = 'ask') => {
    setBusy(true);
    setError(null);
    try {
      const saved = await api<{ name: string }>('/files/from-mail', 'POST', {
        box, blob_id: attachment.blob_id, name: attachment.name, type: attachment.type, folder, on_clash: onClash,
      });
      setClash(null);
      setDone(saved.name);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setClash(folder);
      else setError(describe(e));
    } finally {
      setBusy(false);
    }
  };
  if (done) {
    return (
      <Modal title="Saved to Files" onClose={onClose}>
        <div class="ui-modal__body"><p>{done} is in Files now.</p></div>
        <div class="ui-modal__foot"><Button variant="primary" onClick={onClose}>OK</Button></div>
      </Modal>
    );
  }
  if (clash) {
    return (
      <Modal title={`${attachment.name} is already there`} onClose={() => setClash(null)}>
        <div class="ui-modal__body"><p>That folder already has a file called {attachment.name}.</p></div>
        <div class="ui-modal__foot">
          <Button variant="primary" busy={busy} onClick={() => void save(clash, 'replace')}>Replace it</Button>
          <Button busy={busy} onClick={() => void save(clash, 'keep')}>Keep both</Button>
          <Button onClick={() => setClash(null)}>Choose another folder</Button>
        </div>
      </Modal>
    );
  }
  return (
    <FilesPicker mode="folder" title={`Save ${attachment.name} to Files`} busy={busy} error={error}
                 action={(_, folder) => `Save in ${folder.name}`} onPick={(folder) => void save(folder)} onClose={onClose} />
  );
}
