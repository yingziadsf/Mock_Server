import zipfile, hashlib
z = zipfile.ZipFile('deploy_out/Mock_Server_patch-20261112-1439.zip')
names = [n.replace('\\', '/') for n in z.namelist()]
print('entries:', len(names))
print('backend .py:', len([n for n in names if '/backend/' in n and n.endswith('.py')]))
print('dist files:', len([n for n in names if '/frontend/dist/' in n]))
dep = z.read([n for n in names if n.endswith('deploy.sh')][0])
rol = z.read([n for n in names if n.endswith('rollback.sh')][0])
for label, data, path in [('deploy.sh', dep, 'rollback-audit/fixed-deploy.sh'), ('rollback.sh', rol, 'rollback-audit/fixed-rollback.sh')]:
    disk = open(path, 'rb').read()
    same = data == disk
    print(label, 'zip sha', hashlib.sha256(data).hexdigest()[:12], '| disk sha', hashlib.sha256(disk).hexdigest()[:12], '| byte-identical:', same)
    if not same:
        print('  zip len', len(data), 'disk len', len(disk))
        for i in range(min(len(data), len(disk))):
            if data[i] != disk[i]:
                print('  first diff at', i, 'zip', data[max(0,i-20):i+20], 'disk', disk[max(0,i-20):i+20])
                break
