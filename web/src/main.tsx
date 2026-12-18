import { render } from 'preact';
import { configureUi, startFit, startTheme } from '@studioapps/ui';
import { App } from './app';
import { BASE, navigate } from './router';

configureUi({ navigate, prefsPrefix: 'ib_ui_', basePath: BASE });
startTheme();
// Scaled to the window, like AstrologyStudio's Fit to screen.
startFit();
render(<App />, document.getElementById('app')!);
