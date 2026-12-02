import { spawn } from 'node:child_process';
import { connect, createServer } from 'node:net';

// The Linux CLI accepts its OAuth callback only on its own loopback interface.
// Docker publishes this relay only to 127.0.0.1:8421 on the Windows host.
const relay = createServer(browser => {
  const cli = connect(8421, '127.0.0.1');
  browser.on('error', () => cli.destroy());
  cli.on('error', () => browser.destroy());
  browser.on('close', () => cli.destroy());
  cli.on('close', () => browser.destroy());
  browser.pipe(cli).pipe(browser);
});

relay.listen(18421, '0.0.0.0', () => {
  const login = spawn('airwallex', process.argv.slice(2), { stdio: 'inherit' });
  for (const signal of ['SIGINT', 'SIGTERM']) {
    process.on(signal, () => login.kill(signal));
  }
  login.on('exit', code => {
    relay.close();
    process.exitCode = code ?? 1;
  });
});
