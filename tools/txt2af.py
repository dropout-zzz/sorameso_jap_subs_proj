#!/usr/bin/env python

from argparse import ArgumentParser

from dropout_argparse_ext import FileType2

from annotation_file import AnnotationFile, DialogueLine, Annotation, PlainAnnotation, annotation_save

def main():
  ap = ArgumentParser()
  ap.add_argument('TXT_FILE', type=FileType2('r'))
  ap.add_argument('-o', '--out-af', type=FileType2('w'), required=True)

  args = ap.parse_args()

  af = AnnotationFile()

  for line in map(lambda s: s.removesuffix('\n'), args.TXT_FILE):
    if line.strip() == '':
      af.lines.append(DialogueLine())
      continue

    af.lines.append(DialogueLine(fragments=[Annotation(inner=PlainAnnotation(text=line), unfinished=True)]))

  af.validate()

  args.out_af.write(annotation_save(af))
  args.out_af.write('\n')

main()
