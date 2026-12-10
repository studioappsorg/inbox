import { render } from 'preact';
import { configureUi, startTheme } from '@studioapps/ui';
import { App } from './app';
import { BASE, navigate } from './router';

configureUi({ navigate, prefsPrefix: 'ib_ui_', basePath: BASE });
startTheme();
render(<App />, document.getElementById('app')!);
