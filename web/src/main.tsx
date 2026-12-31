import { render } from 'preact';
import { configureUi, startFit, startTheme } from '@studioapps/ui';
import { App } from './app';
import { startApp } from './phone';
import { startPush } from './push';
import { BASE, navigate } from './router';

configureUi({ navigate, prefsPrefix: 'ib_ui_', basePath: BASE });
startTheme();
// Scaled to the window, like AstrologyStudio's Fit to screen.
startFit();
startApp();
startPush();
// How much room this browser's scrollbars take (none for ones that float over the page): styles.css.
function scrollbar(): void {
  const box = document.createElement('div');
  box.style.cssText = 'position:absolute;visibility:hidden;width:100px;height:100px;overflow:scroll';
  document.body.append(box);
  document.documentElement.style.setProperty('--scrollbar', `${box.offsetWidth - box.clientWidth}px`);
  box.remove();
}
scrollbar();
addEventListener('resize', scrollbar);
render(<App />, document.getElementById('app')!);
