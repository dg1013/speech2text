" Keeps this vim to one folder, $S2T_FOLDER, for the scribe's clipboard edits (s2t/sinks/vim_folder.py): files
" outside it can't be opened, read in, written or appended to, symbolic links included. scripts/vim_folder.sh
" sources this and also starts vim in restricted mode (-Z: no shell, no Python), without ~/.vimrc and plugins,
" and without swap, backup, undo or viminfo files.
let s:root = fnamemodify(resolve($S2T_FOLDER), ':p')
if empty($S2T_FOLDER) || !isdirectory(s:root)
  echoerr 's2t: S2T_FOLDER is not a folder: ' . $S2T_FOLDER
  qall!
endif

function! s:Inside(name) abort
  let l:path = resolve(fnamemodify(a:name, ':p'))
  return l:path ==# s:root[:-2] || stridx(l:path, s:root) == 0
endfunction

function! s:Guard() abort
  let l:name = expand('<afile>')
  if !empty(l:name) && !s:Inside(l:name)
    throw 's2t: this vim edits only files in ' . s:root . ', not ' . l:name
  endif
endfunction

augroup s2t_folder
  autocmd!
  autocmd BufReadPre,FileReadPre,BufWritePre,FileWritePre,FileAppendPre * call s:Guard()
augroup END

set nobackup nowritebackup noundofile noswapfile viminfo=
execute 'cd' fnameescape(s:root)
